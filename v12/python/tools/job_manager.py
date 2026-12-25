"""The one entry point onto the v12 Job manager: submit, status, serve.

W71875. THREE SUBCOMMANDS AND NO FOURTH. `submit` records one bounded
multi-Job submission; `status` prints the read-only projection; `serve` runs
the long-lived control loop. Everything else an operator used to do by hand --
issuing an offer, taking a claim, deciding what is next -- is what `serve`
derives, which is the point of the leaf.

WHAT THIS TOOL WILL NOT CONSTRUCT. It does not mint an authority session and
it does not mint bearers. `baton_v12.worker_manager` states its own rule --
the manager consumes an already-minted, participant-bound session that trusted
deployment supplies -- and a command-line tool that built one would be a way
to obtain authority by running a script in the checkout. So `serve` takes
`--operations module:attribute`, imports exactly that name, and calls it with
the two open stores; supplying the port, the mint and the bearer delivery is
the deployment's business and remains visible in the deployment's own code.

`submit` and `status` need no such capability. A submission is recorded in the
Job store alone, and a status assembled without the manager's control store
says so in its own `canonical` member rather than reporting an empty pipeline
as a quiet one.

JSON ON STDOUT, ONE DOCUMENT PER RUN. The output is the versioned document the
package answers with, so a program consuming this tool and a program calling
the package read the same thing.

THE TWO STORES ARE SEPARATE OPERANDS AND ARE NOT ASSUMED TO BELONG TOGETHER.
Review [P1]: `--store` and `--control` are chosen independently, so pointing a
second Job store at a control store another one is already driving is a typo
away. Nothing here pairs them by configuration; the package proves each
canonical act against the persisted Job/stage intent instead, and a control
store holding somebody else's offer under this store's derived identity refuses
rather than being adopted or projected.
"""
from tools import command_errors

import contextvars
import importlib
from pathlib import Path
import json
import os
import sys

from baton_v12.contracts import ContractRefusal
from baton_v12.contracts.errors import name_value
from baton_v12.job_manager.reading import _ReadOnly, _Observing, _refuses
from baton_v12.job_manager import (JobStore, ManagerOperations, Unobserved,
                                   admit_fresh_attempt, create_template_job,
                                   read_submission, reconcile, serve,
                                   submit)
from baton_v12.job_manager import templates
from baton_v12.worker_manager import ControlStore
from baton_v12.worker_manager import attempts, boundaries, intake, oci, tokens

__all__ = ["main"]


def _utc_clock():
    """The one instant source this tool builds, when a caller supplies none.

    Built once and threaded through, because a tool that called
    `datetime.now()` in three places would have three clocks and a fixture
    pinning one would silently not pin the others.
    """
    from datetime import datetime, timezone

    def now():
        moment = datetime.now(timezone.utc)
        return (moment.strftime("%Y-%m-%dT%H:%M:%S.")
                + f"{moment.microsecond // 1000:03d}Z")

    return now


def _job_store(taken, clock):
    """The one place every command opens its Job store.

    W83781: AND THE AUTHORITY BINDING IS THREADED THROUGH IT, for all three
    commands. It is a stable public identity rather than a capability, so
    `submit` and read-only `status` still construct no Authority, open no
    Authority store and hold no session -- they name the Authority their Job
    store belongs to, and a store that says it belongs to another one refuses
    without being touched.
    """
    return JobStore.open(taken.store, authority_uuid=taken.authority_uuid,
                         incarnation=taken.incarnation, clock=clock)


def _observing_job_store(taken, clock):
    """The Job store a STATUS opens: existing, recognized, and never written.

    W316915. `status` is advertised as observational and reached its store
    through `_job_store` above -- which is `JobStore.open`, and that opener
    CREATES an absent store, ADOPTS or MIGRATES an existing one and REQUESTS
    WAL. So the one command an operator runs to look at a pipeline was the one
    command that could initialize or carry forward the store it was looking at,
    and on a store or directory it may not write it failed instead of reading.

    `open_readonly` is the counterpart this store already had and this tool
    never used: `mode=ro`, no creation, no initialization of an empty file, no
    migration, no WAL request and NO WRITABLE FALLBACK -- a read that fails is
    a refusal rather than a retry with write access. The Authority binding and
    the schema recognition are still proved, because reading one Authority's
    pipeline under another's name would report somebody else's work as this
    one's.

    SUBMIT AND SERVE ARE UNTOUCHED and still use `_job_store`: they act, so
    they need an opener that may create and adopt.
    """
    return JobStore.open_readonly(
        taken.store, authority_uuid=taken.authority_uuid,
        incarnation=taken.incarnation, clock=clock)


def _read(path):
    if path == "-":
        return sys.stdin.read()
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


# -- W275774: THE OVERDUE-RESOURCE PASS THIS DEPLOYMENT SERVES ----------------
#
# Review 17:17:15Z: an optional hook `serve` never receives is not a production
# connection. So the pass is composed HERE, where a deployment tool belongs, and
# handed to `serve` on every serving run.
#
# THE ADAPTER IS LEAN ON PURPOSE. Reclaiming needs exactly two engine acts -- stop
# the exact container and ask what that identity now is -- and neither needs mounts,
# deliveries or an assignment. So this composes `oci.stop_vector` and
# `oci.inspect_vector` directly instead of building a full runtime adapter, which
# would require roots a reclaim has no business naming.


# W275774: THE TWO BOUNDS A TICK'S EXPIRY WORK HAS, stated exactly.
#
# A reclaim's engine calls are short by nature -- stop one container, describe one
# identity -- so the 600-second default this tool uses elsewhere is the wrong bound
# for them, and the number of resources one tick visits is capped so a backlog is
# worked through ACROSS ticks rather than inside one.
#
# WHAT THE ARITHMETIC ACTUALLY SAYS, restated as the reclaim grew a third act. A
# reclaim now makes at most THREE engine calls -- stop, remove, inspect -- each bounded
# by `_RECLAIM_SECONDS`, for each of at most `_RECLAIM_CANDIDATES` resources. That is a
# COMMAND ALLOWANCE of 3 * 30 * 16 = 1440 seconds, and the 960 in earlier records is
# historical. It is an upper bound on time spent waiting for THOSE calls and NOT a
# whole-loop latency: the ending's own observation and custody acts are additional, and
# nothing here bounds the database work.
_RECLAIM_SECONDS = 30
_RECLAIM_CANDIDATES = 16


def _engine_runner(argv, *, seconds=None):
    """One engine invocation, as a subprocess. The same shape `single_worker` uses."""
    import subprocess

    finished = subprocess.run(argv, capture_output=True,
                              timeout=600 if seconds is None else seconds)
    return {"status": finished.returncode,
            "stdout": finished.stdout.decode("utf-8", "replace"),
            "stderr": finished.stderr.decode("utf-8", "replace")}


class _ReclaimAdapter:
    """The two verbs a reclaim performs, over one engine.

    W275774 review 17:27:42Z found three defects here and all three were the same
    mistake in different clothes: reading a POSITIVE fact out of evidence that did
    not carry it.

      * A missing engine socket answers "no such file or directory", and a substring
        test for "no such" turned an UNREACHABLE ENGINE into a gone container. So
        absence is now recognised only from an exact missing-CONTAINER answer that
        NAMES the identity that was asked about.
      * An inspection that described some other container was accepted for the one
        requested. The body's own identity is now compared.
      * `Running: null` is not `false`. A non-boolean is not a state, so it answers
        uncertain rather than quiescent.

    Everything unrecognised answers `uncertain`, which the reclaim treats as a hold.
    That is the only safe default: a resource whose writer may still exist stays
    held, and nothing here converts a fault into a licence.
    """

    def __init__(self, engine, run, custodian_image_digest=None):
        self._engine = engine
        self._run = run
        # W275774 review 18:02:47Z: THE CUSTODIAN, when the deployment configures one.
        #
        # I claimed both P1s closed last claim and that was wrong: this adapter never
        # had `normalize_directory`, so the conditional ending ALWAYS took the
        # awaits-normalizing branch and no production path ever completed a
        # revoked-resource ending. The reviewer was right to keep the finding open.
        #
        # What the custodian act actually needs is small -- the engine, the runner and
        # a custodian image digest, exactly as `oci.OciAdapter.normalize_directory`
        # uses them. It needs no roots and no deliveries, which is why this lean
        # adapter can carry it without becoming the full runtime adapter.
        self.custodian_image_digest = custodian_image_digest

    def _asked(self, argv):
        """One engine invocation whose FAULTS are answers rather than escapes.

        `subprocess` raises `TimeoutExpired` and an unreachable binary raises
        `OSError`; neither is a `ContractRefusal`, so before this they escaped the
        reclaim's own catch and ended the whole serving pass. An engine that could
        not be asked is an UNKNOWN, which is a hold.
        """
        try:
            return self._run(argv, seconds=_RECLAIM_SECONDS)
        except (ContractRefusal, KeyboardInterrupt, SystemExit):
            # W275774 review 17:35:44Z: NARROWED. A `BaseException` catch swallowed
            # `KeyboardInterrupt` and `SystemExit`, so an operator stopping this
            # process was reported as an engine that could not be asked. A refusal is
            # the caller's to handle and an interruption is the operator's; neither is
            # an observation.
            raise
        except Exception as fault:                         # noqa: BLE001
            return {"status": -1, "stdout": "",
                    "stderr": f"the engine could not be asked: {fault!r}"}

    def stop_expired(self, command):
        # W275774 review 2026-09-26T20-07-17Z: NAMED FOR THE ACT IT PERFORMS. This
        # adapter exists for the expiry sweep alone; offering the cancellation's
        # `stop` name was what gave that capability a second crossing owner.
        taken = boundaries.document(command, "a reclaim stop command",
                                    required=("runtime_id", "operation_id"))
        answer = self._asked(oci.stop_vector(self._engine,
                                             runtime_id=taken["runtime_id"]))
        if answer["status"] != 0:
            raise ContractRefusal(
                "runtime-observation", "quiescence-unknown",
                f"the engine did not stop {taken['runtime_id']!r}: "
                f"{answer['stderr'][:240]!r}")
        return {"runtime_id": taken["runtime_id"],
                "operation_id": taken["operation_id"]}

    def remove(self, command):
        """The removal that makes absence REACHABLE, correlated to the reclaim.

        W275774 review 17:54:31Z: a stop-only reclaim left the container present, so no
        later observation could report `absent` and the revoked-resource ending could
        never run. Stopping and removing are separate facts and stay separate verbs: a
        container that stopped but could not be removed is still holding its mounts.
        """
        taken = boundaries.document(command, "a reclaim remove command",
                                    required=("runtime_id", "operation_id"))
        answer = self._asked(oci.destroy_vector(self._engine,
                                                runtime_id=taken["runtime_id"]))
        if answer["status"] != 0 and self._missing(
                taken["runtime_id"], answer["stderr"]) != "absent":
            # A REMOVAL OF SOMETHING ALREADY GONE IS NOT A FAILURE, and that is the one
            # non-zero answer this accepts -- exactly, by the same parsed identity rule
            # as the observation.
            raise ContractRefusal(
                "runtime-observation", "quiescence-unknown",
                f"the engine did not remove {taken['runtime_id']!r}: "
                f"{answer['stderr'][:240]!r}")
        return {"runtime_id": taken["runtime_id"],
                "operation_id": taken["operation_id"]}

    def surviving_helpers(self, store, *, assignment_id, seconds=None,
                          reclaim=None):
        """WHICH custody helpers of this attempt still answer -- and it starts nothing.

        W285465 under OWNER-NO-AUTOMATIC-NORMALIZATION-20260928. The selected completion
        and recovery endings may no longer run a normalization helper, so the committed
        custody receipt that used to justify reporting "no surviving writer" is not
        available to them. What replaces it has to be ESTABLISHED, and this is the seam
        that can: the custodian image digest and the engine live here, and
        `custody.surviving_helpers` is a READ -- the journal's recorded episodes, with an
        uncleared one surviving whatever the engine says, and the engine asked for each
        derived name.

        NOTHING IS CREATED OR STARTED, which is the whole point: it answers the writer
        half of a truthful cessation without the helper the owner ruling forbids here.
        """
        from baton_v12.worker_manager import custody as _custody

        # W285465 review 2026-09-28T03-13-46Z: THE CALLER'S ALLOWANCE BOUNDS THIS READ.
        # My first cut handed the raw runner over, so twelve `ps` vectors each took the
        # package maximum while the ending had been given seconds=7 and reclaim=3. Every
        # vector this read issues is a RECLAMATION verb -- it starts nothing -- so each
        # spends the total and is clamped by its own maximum, which an allowance may only
        # lower. Same wrapper shape `normalize_directory` already uses.
        run = self._run
        if seconds is not None or reclaim is not None:
            def bounded(argv, *, seconds=None, _run=self._run, _work=seconds,
                        _total=reclaim if reclaim is not None else seconds):
                most = (_custody.CUSTODY_ACT_SECONDS if seconds is None
                        else seconds)
                # W285465 review 2026-09-28T03-17-54Z: A DO-NOT-START CONTRACT.
                #
                # My closure lowered the allowance and then called the runner anyway, so
                # an EXHAUSTED budget still sent twelve listings with zero seconds. An
                # allowance that has run out is not a small allowance; it is permission
                # this act no longer has, and the vector must not be issued at all.
                #
                # AND IT IS RE-READ BETWEEN VECTORS, because a deployment may hand a
                # CALLABLE remaining-budget -- exhaustion that arrives mid-read has to be
                # seen by the next vector rather than by a value captured once.
                total = _total() if callable(_total) else _total
                if total is None:
                    total = _work
                granted = _custody.allowed(total, most)
                if granted is None or granted <= 0:
                    raise ContractRefusal(
                        "refused", "precondition",
                        f"this act's allowance is exhausted ({name_value(granted)} "
                        f"seconds), so {name_value(argv[1] if len(argv) > 1 else None)} "
                        f"is not issued; an exhausted allowance is permission this act "
                        f"no longer has rather than a smaller one")
                return _run(argv, seconds=granted)

            run = bounded
        return _custody.surviving_helpers(
            self._engine, run, store, assignment_id,
            image_digest=self.custodian_image_digest)

    def normalize_directory(self, store, *, assignment_id, which, seconds=None,
                            reclaim=None):
        """One custody act, delegated to the normalization owner.

        Present only when a custodian image is configured: `_reclaiming` composes this
        adapter WITHOUT the capability otherwise, so the ending's own capability check
        refuses rather than this method pretending to normalize.

        W275774 review 18:11:15Z: THE SUPPLIED ALLOWANCES ARE HONOURED, not dropped.
        My first cut did `del seconds, reclaim`, which silently discarded the caller's
        budget -- so a caller that bounded an ending's remaining time got an unbounded
        custody act instead. The wrapper below is `oci.OciAdapter.normalize_directory`'s
        established pattern, reused rather than reinvented: each vector keeps its own
        maximum, an allowance can only LOWER it, and the ACTING vector spends the work
        budget while every other vector spends the total.
        """
        from baton_v12.worker_manager import custody as _custody

        run = self._run
        if seconds is not None:
            def bounded(argv, *, seconds=None, _run=self._run, _work=seconds,
                        _total=reclaim if reclaim is not None else seconds):
                most = (_custody.CUSTODY_ACT_SECONDS if seconds is None
                        else seconds)
                acting = len(argv) > 1 and argv[1] == "run"
                return _run(argv, seconds=_custody.allowed(
                    _work if acting else _total, most))

            run = bounded
        return _custody.custody_act(
            self._engine, run,
            image_digest=self.custodian_image_digest, store=store,
            assignment_id=assignment_id, operation="normalize", which=which)

    def observe(self, runtime_id):
        answer = self._asked(oci.inspect_vector(self._engine,
                                                runtime_id=runtime_id))
        if answer["status"] != 0:
            return {"runtime_id": runtime_id,
                    "state": self._missing(runtime_id, answer["stderr"]),
                    "why": f"the engine answered {answer['stderr'][:240]!r}"}
        described = self._described(runtime_id, answer["stdout"])
        if described is None:
            return {"runtime_id": runtime_id, "state": "uncertain",
                    "why": "the engine's description could not be read as this "
                           "exact identity's state"}
        return described

    @staticmethod
    def _missing(runtime_id, stderr):
        """`absent` ONLY for an exact missing-container answer about THIS identity.

        W275774 review 17:35:44Z: a substring test accepted
        "No such container: container-a-other" as the absence of `container-a`. So the
        identity is PARSED OUT of the message and compared exactly -- an answer about
        a neighbouring name says nothing about this one, and freeing a resource on it
        would be the worst possible misreading.
        """
        said = (stderr or "")
        for marker in ("No such container:", "No such object:"):
            at = said.find(marker)
            if at < 0:
                continue
            named = said[at + len(marker):].strip().split()[0:1]
            if named and named[0] == runtime_id:
                return "absent"
        return "uncertain"

    @staticmethod
    def _described(runtime_id, stdout):
        """The exact identity's own state, or `None` when that is not what arrived."""
        try:
            body = json.loads(stdout)
        except (TypeError, ValueError):
            return None
        if isinstance(body, list):
            if len(body) != 1:
                return None
            body = body[0]
        if not isinstance(body, dict):
            return None
        named = body.get("Id")
        if not isinstance(named, str) or named != runtime_id:
            # EXACT, AND NOTHING LOOSER. Review 17:35:44Z: my bidirectional prefix
            # rule accepted an EMPTY `Id` for every identity (everything starts with
            # "") and accepted `container-a-other` for `container-a`. A prefix is not
            # an identity. If short-id resolution is ever needed it will be an
            # explicit, validated canonicalisation with its own cases, not a
            # comparison that happens to be lenient.
            return None
        state = body.get("State")
        if not isinstance(state, dict):
            return None
        running = state.get("Running")
        if running is not True and running is not False:
            return None
        return {"runtime_id": runtime_id,
                "state": "running" if running else "quiescent",
                "why": "the engine described this exact identity"}


class _Reclaiming:
    """The lean adapter WITHOUT the custody verb, for a deployment that configured
    no custodian image. Composed explicitly rather than by omission so the reason is
    readable at the seam that decides it."""

    def __init__(self, adapter):
        self.stop_expired = adapter.stop_expired
        self.remove = adapter.remove
        self.observe = adapter.observe


def _reclaiming(control, engine, run, custodian=None):
    """One expiry pass over every attempt that has a runtime to reclaim.

    BOUNDED, which review 17:17:15Z asked for by name: it walks the attempts this
    manager itself recorded with an attached runtime, so the work per tick is the
    number of live attempts rather than the whole journal, and each attempt's own
    reclaim decides in its own transactions whether anything is overdue at all.

    ONE ATTEMPT'S REFUSAL DOES NOT END THE PASS, and this is the visible policy
    `manager.serve` deliberately does not choose: a sweep that died on one unreachable
    engine would leave every OTHER overdue resource held. The refusals are collected
    and answered, never swallowed.
    """
    governance = tokens.workspace_governance()
    # THE CAPABILITY IS COMPOSED ONLY WHEN IT CAN BE HONOURED. Without a configured
    # custodian image there is no normalization this pass can perform, and an adapter
    # advertising the verb anyway would turn the ending's refusal into a false start.
    adapter = _ReclaimAdapter(engine, run, custodian_image_digest=custodian)
    if custodian is None:
        adapter = _Reclaiming(adapter)
    # W275774 review 17:40:10Z [P1]: THE CAP WAS NOT FAIR, only bounded.
    #
    # A capped pass that always started at the beginning visited the SAME first
    # sixteen held resources on every tick, so a seventeenth was never reached at
    # all -- a bound that starves is worse than the unbounded sweep it replaced,
    # because the starved resource is held forever with nothing ever looking at it.
    #
    # So the pass remembers where it stopped and the next one CONTINUES AFTER IT,
    # wrapping around. Eligibility is still decided per attempt in its own
    # transactions, so rotation changes only the ORDER in which candidates are
    # visited -- never whether one qualifies -- and unknown holds are untouched.
    resumed = [None]
    # W275776 (Child C): THE UNCERTAIN HALF HAS ITS OWN CURSOR, for the same fairness
    # reason the overdue half does. The two sets overlap only by accident -- an
    # unresolved launch is usually NOT overdue -- so sharing one cursor would let a
    # long run of overdue candidates starve the unresolved ones and vice versa.
    resumed_unresolved = [None]

    def pass_over_attempts(*, now):
        del now
        reclaimed, refused = [], []
        # W275776, TOK-10: "Restart recovery processes overdue AND UNCERTAIN tokens
        # before admitting conflicts." The uncertain visit runs FIRST and separately.
        #
        # MEASURED BEFORE IT WAS WRITTEN: `_governed_candidates` selects on
        # `governance.overdue(...)`, so an outstanding token whose LAUNCH nobody settled
        # was no candidate at all until its lifetime ran out -- and the reviewer's probe
        # showed this pass making ZERO engine calls for exactly that state. The token
        # record already knew the container it had bound; nothing was looking at it.
        unresolved = _observing_unresolved(control, governance, adapter,
                                          resumed_unresolved)
        chosen = _after(_governed_candidates(control, governance),
                        resumed[0])[:_RECLAIM_CANDIDATES]
        if chosen:
            resumed[0] = chosen[-1]["runtime_attempt_id"]
        for row in chosen:
            try:
                outcome = intake.reclaim_expired_resource(
                    control, adapter,
                    attempt_id=row["runtime_attempt_id"], govern=governance)
                # W275774 review 17:54:31Z: AND THE ENDING RUNS IN THE SAME PASS.
                #
                # There was no production caller of `settle_revoked_resource` at all,
                # so a revoked resource was never normalized or returned by anything.
                # The reclaim withdraws and removes; the ending accounts for the roots
                # and returns. Running them in one pass is what makes the lifecycle
                # actually close -- and the ending refuses on its own preconditions
                # (revoked, absent now, no activation in flight) rather than trusting
                # what the reclaim just did.
                # AND THE ENDING ONLY IF THIS ADAPTER CAN NORMALIZE, which the lean
                # one cannot. Measured rather than assumed: wiring the ending in
                # unconditionally refused with "the runtime adapter's
                # directory-custody act is a capability this manager calls; this is
                # none". W285465 under the owner supersession at 294568/294616: THAT
                # CONDITION IS GONE. The revoked settlement no longer performs or requires any
                # custody act -- it observes the exact container's termination, records the
                # execution status, preserves the workspace as is and releases the exact gate --
                # so gating it on a custodian composition held every reclaimed resource on this
                # lean pass for a capability the ending does not use. The two verbs a reclaim
                # needs are the two verbs it needs.
                if outcome.get("reclaimed") in ("held", "returned"):
                    outcome = dict(outcome, ending=intake.settle_revoked_resource(
                        control, adapter,
                        attempt_id=row["runtime_attempt_id"], govern=governance))
                reclaimed.append(outcome)
            except ContractRefusal as refusal:
                refused.append({"attempt_id": row["runtime_attempt_id"],
                                "why": refusal.message})
            except (KeyboardInterrupt, SystemExit):
                # THE OPERATOR'S, NOT THIS PASS'S. Stopping the process is not an
                # attempt-level fault and must not be recorded as one.
                raise
            except Exception as fault:                     # noqa: BLE001
                # W275774 review 17:27:42Z: A FAULT IS NOT A LICENCE AND NOT AN END.
                # `TimeoutExpired` and `OSError` are not `ContractRefusal`s, so before
                # this they escaped and ended the whole pass -- leaving every OTHER
                # overdue resource unreclaimed because one engine hung. The resource
                # for this attempt stays held, because nothing was confirmed.
                refused.append({"attempt_id": row["runtime_attempt_id"],
                                "why": f"the reclaim faulted: {fault!r}"})
        return {"reclaimed": reclaimed, "refused": refused,
                "resumes_after": resumed[0],
                # W275776: THE EXACT UNRESOLVED EXECUTIONS, reported rather than acted on
                # -- see `_observing_unresolved` for why this pass observes and holds
                # rather than attaching.
                "unresolved": unresolved,
                "unresolved_resumes_after": resumed_unresolved[0]}

    return pass_over_attempts


def _observing_unresolved(control, governance, adapter, resumed):
    """Visit each persisted UNCERTAIN token, ask the engine about it, and report.

    W275776 (Child C), TOK-10 and HOST-2. A restart reconciles "the recorded attempt,
    token, launch operation, engine object, command receipt and custody state", and the
    uncertain half of that had no visitor: the expiry scan selects overdue tokens, and an
    interrupted launch leaves an outstanding token whose activation was admitted and never
    settled, usually well inside its deadline.

    WHAT THIS DOES, and the boundary is deliberately narrow:

      * `tokens.unresolved` answers the set, with the execution, operation, launch,
        container and deadline the token itself recorded. That is the exact reference
        REC-4 requires an unknown to carry.
      * For each one, the engine is asked ONE bounded question -- does the container this
        generation bound still exist, and what is it -- through the same `observe` verb
        the reclaim already uses. Outside every transaction.
      * The answer is REPORTED and the hold is RETAINED. Nothing here attaches, returns,
        revokes, stops or dispatches.

    WHY IT DOES NOT ATTACH, which is the part worth stating rather than discovering.
    `attempts.reconcile_runtime` is the accepted act that attaches an execution, and it
    requires a DELIVERY-SCOPED adapter: its `list` compares the engine's reported image
    against the exact image that delivery resolved, which this lean reclaim adapter has no
    way to know. Handing it an adapter that skipped that comparison would be a second,
    weaker spelling of a boundary that exists to stop a stale image being adopted on
    matching labels alone. So the observation stays here and the ATTACHMENT stays with the
    worker path that holds the delivery -- `tools/single_worker.py`'s own restart branch,
    which already reconciles from `start-requested`. This pass makes that path's work
    discoverable and keeps the resource held until then.

    AND POSITIVE ATTACHMENT WOULD NOT BE A SETTLEMENT ANYWAY. Finding the container alive
    says nothing about whether the launch this manager never saw return completed, and it
    is not permission to dispatch again; the activation stays unsettled, which is what
    keeps the resource held. An `absent` answer is likewise not an ending: the accepted
    ending for a proved non-launch is `intake.authorize_failed_start_cleanup`, which needs
    the failed-start record this cut may never have written. Both are reported.

    BOUNDED AND FAIR, with its own rotation cursor, and per-attempt fault isolation: an
    engine that cannot be asked about one execution leaves the others visited.
    """
    found = []
    visited = set()
    for row in _after(_governed_rows(control, governance),
                      resumed[0])[:_RECLAIM_CANDIDATES]:
        resumed[0] = row["runtime_attempt_id"]
        try:
            domain = tokens.domain_of("workspace", governance.identity(row))
        except ContractRefusal:
            continue
        # ONE DOMAIN IS REPORTED ONCE. W275776 review 2026-09-27T11-52-29Z: serial attempts
        # over one retained resource share a domain, so the discovery can reach the same
        # generation through several rows -- and reporting it once per row would be the same
        # unknown said several times.
        if domain in visited:
            continue
        visited.add(domain)
        for held in tokens.unresolved(control, domain):
            report = {"domain": held["domain"], "generation": held["generation"],
                      "execution": held["execution"],
                      "operation": held["operation"], "launch": held["launch"],
                      "container": held["container"],
                      "expires_at": held["expires_at"],
                      "expired": held["expired"],
                      # W275776 R2: WHICH CUT THIS IS, carried from the token's own record.
                      # `bound-not-admitted` and `admitted-unsettled` are different unknowns
                      # -- an inert created container against one that may be running -- and
                      # an operator reading this report needs to be told which.
                      "cut": held["cut"], "held": True}
            if held["container"] is None:
                # NOTHING TO ASK ABOUT BY ID. The launch is journalled and no container
                # identity was ever bound, so there is no engine object to observe -- the
                # hold is the whole answer.
                found.append(dict(report, observation="no-container-bound"))
                continue
            try:
                answered = adapter.observe(held["container"])
            except (KeyboardInterrupt, SystemExit):
                raise
            except ContractRefusal as refusal:
                # `uncertain` IS THIS MODULE'S EXISTING WORD for "this manager could not
                # establish what exists", and `_ReclaimAdapter` already answers it for
                # everything unrecognised. Measured while writing the cases: an
                # unreachable engine never reaches these branches at all because the
                # adapter converts the fault into that answer itself -- so inventing a
                # second word here would have described the same state two ways.
                found.append(dict(report, observation="uncertain",
                                  why=refusal.message))
                continue
            except Exception as fault:                     # noqa: BLE001
                found.append(dict(report, observation="uncertain",
                                  why=f"the engine could not be asked: {fault!r}"))
                continue
            observed = dict(report, observation=answered.get("state", "uncertain"),
                            why=answered.get("why"))
            # W275776 R2: AND A CONTRADICTION IS SAID OUT LOUD RATHER THAN AVERAGED AWAY.
            #
            # The attempt row may name a DIFFERENT runtime than the one this generation's
            # token authorized. OBSERVED, AND DELIBERATELY NOT ENDORSED HERE:
            # `reconcile_runtime` today attaches whichever container carries the attempt's
            # complete label set, which a probe of mine measured after expecting a refusal.
            # W275776 reviews 2026-09-27T11-52-29Z and 12-00-40Z are explicit that measuring
            # that behaviour is NOT authority to substitute a container bound to another token
            # identity, and no predecessor acceptance covers such a substitution. So this code
            # takes no position on whether the attachment is right; it only reports that the
            # two names disagree.
            #
            # Either way the two names disagree, and the disagreement matters: the resource's
            # stop and expiry path acts on the BOUND container while the attempt's own
            # ending acts on the attached one. So it is reported, and the hold stands. The
            # review's instruction is exactly this -- a contradictory observation is held,
            # never resolved by picking one.
            # AND THE ATTACHMENT IS THE TOKEN OWNER'S OWN, not the discovery row's.
            #
            # W275776 review 2026-09-27T11-52-29Z [P2], reproduced and confirmed: this read
            # `row["runtime_id"]`, and a row is only how the DOMAIN was discovered. A
            # historical attempt over the same retained resource carries its own old runtime,
            # so the report named the current execution and its correct bound container while
            # claiming a contradiction taken from somebody else's row -- a false actionable
            # contradiction, which is worse than none. The owner is the execution the TOKEN
            # names, and it is read here rather than assumed to be the row in hand.
            try:
                owner = attempts._require_attempt(control, held["execution"])
            except ContractRefusal as refusal:
                observed["attachment"] = "unreadable"
                observed["attachment_why"] = refusal.message
                found.append(observed)
                continue
            attached = owner["runtime_id"]
            if attached is not None and attached != held["container"]:
                observed["contradicts_binding"] = attached
            found.append(observed)
    return found


def _after(candidates, attempt_id):
    """The candidates in order, ROTATED to continue after the last one visited.

    Ordered by attempt identity so the rotation is stable across ticks and across
    restarts -- a fresh process begins at the start again, which is a sweep beginning
    at the start rather than a resource being skipped.
    """
    if attempt_id is None:
        return candidates
    for index, row in enumerate(candidates):
        if row["runtime_attempt_id"] > attempt_id:
            return candidates[index:] + candidates[:index]
    # EVERY CANDIDATE SORTS AT OR BEFORE THE LAST ONE VISITED, so the rotation has
    # come round: the next tick starts from the beginning again.
    return candidates


def _governed_rows(control, governance):
    """Every attempt row this manager recorded with a pinned boundary object.

    W275776: the ROW DISCOVERY both halves of recovery share, split out of
    `_governed_candidates` so the overdue half keeps its own eligibility question and the
    uncertain half can ask a different one over the same rows. The query is unchanged and
    the ordering is still by identity, which is what makes both rotations stable.
    """
    del governance
    return list(attempts._attempts(
        control,
        "WHERE workspace_device IS NOT NULL AND workspace_inode IS NOT NULL "
        "ORDER BY runtime_attempt_id"))


def _governed_candidates(control, governance):
    """The attempts whose GOVERNED TOKEN is still outstanding, and only those.

    Review 17:27:42Z corrected the query twice over. `WHERE runtime_id IS NOT NULL`
    was wrong in both directions: it swept every historically attached attempt,
    including ones whose resource was returned long ago, and it SKIPPED an attempt
    whose launch is unresolved precisely because no container was ever attached --
    which is the case an expiry sweep most needs to reach, since an unresolved launch
    may be writing right now.

    So the candidates are chosen by the TOKEN rather than by the runtime column: an
    attempt is a candidate when its own generation is outstanding and unreturned. The
    pinned boundary identity is required, because an attempt with no workspace object
    names no resource; that is a refusal inside `workspace_identity` rather than a
    silent skip, so it is asked here where the answer is a candidacy decision.
    """
    candidates = []
    for row in _governed_rows(control, governance):
        # W275774 review 17:35:44Z: ONLY THE ABSENCE OF A RESOURCE IDENTITY IS
        # SWALLOWED HERE. `overdue` already answers `None` when this attempt reserved
        # no generation, so catching every refusal as "no reservation" was hiding
        # INTEGRITY failures -- a signature that no longer verifies, a record whose
        # owner changed -- behind a candidacy decision. Those must reach the caller.
        try:
            identity = governance.identity(row)
        except ContractRefusal:
            # No pinned workspace object: this attempt names no resource, so it is
            # not a candidate and nothing is wrong.
            continue
        del identity
        outstanding = governance.overdue(
            control, row, operation=attempts._start_operation_id(row))
        if outstanding is not None:
            candidates.append(row)
    # EVERY CANDIDATE IS LISTED, and the CAP IS APPLIED AFTER ROTATION rather than by
    # stopping this scan. Listing is database reads over this manager's own attempts;
    # the expensive part of a tick is the engine, and that is what the cap bounds.
    return candidates


def _emit(document, stream):
    json.dump(document, stream, indent=2, sort_keys=False, ensure_ascii=False)
    stream.write("\n")
    return 0


def _submit(taken, clock, stream):
    with _job_store(taken, clock) as store:
        document = read_submission(_read(taken.document))
        if taken.request_id is None:
            return _emit(submit(store, document), stream)
        from baton_v12.worker_manager import workspaces
        from baton_v12.job_manager import request_acceptance
        taken.instance = _deployment_root(taken.instance)
        try:
            with ControlStore.open_readonly(taken.control, incarnation=taken.incarnation, clock=clock) as control:
                answer = _document_request(taken, store, control, document, request_id=taken.request_id,
                                           project_uuid=taken.project, source_commit=taken.source_commit,
                                           root=taken.instance, route=taken.route)
        except workspaces.ManagerActive:
            answer = request_acceptance.status(store, taken.request_id)
        return _emit(answer, stream)


def _document_request(taken, store, control, document, *, request_id, project_uuid, source_commit, root, route, manual_container=False):
    from tools.creation_ports import InstanceOwnership, NewJobBinding, WorkAuthorization, ProjectAdmission, instance_identity
    identity = instance_identity(root)
    from tools.fresh_attempt_ports import _agreeing
    for key, supplied in (("job_store", taken.store), ("control_store", taken.control), ("authority_store", getattr(taken, "authority", identity["authority_store"]))):
        _agreeing(key, supplied, key, identity)
    deployment = NewJobBinding(root, stream=sys.stderr, identity=identity)
    configuration = deployment.configuration()
    ownership = InstanceOwnership.of(control, configuration, identity=identity)
    authorization = WorkAuthorization.opened(identity["authority_store"], authority_uuid=taken.authority_uuid,
        route=_first_work_route(route), identity=identity, producers=_producers_of(configuration))
    try:
        port = ProjectAdmission(root, authorization, configuration, dict(project_uuid=project_uuid))
        if manual_container:
            from baton_v12.job_manager.request_acceptance import create_manual
            return create_manual(store, document["job_id"], {key: value for key, value in document.items() if key != "job_id"}, request_id=request_id, project_uuid=project_uuid,
                                 source_commit=source_commit, project_admission=port, ownership=ownership)
        return submit(store, document, request_id=request_id, project_uuid=project_uuid, source_commit=source_commit,
                      project_admission=port, ownership=ownership)
    finally:
        authorization.dispose()


def _fresh_attempt(taken, clock, stream):
    """W358969 / DESIGN REC-7: THE CLI REQUESTS THE OPERATION AND REPORTS IT.

    Everything this function decides is which owner each port reaches. It
    holds no rule about cessation, uniqueness, replay, Work reuse or binding
    compatibility -- those are `fresh_attempt.admit`'s and they are enforced
    inside this store's own lock, which is the whole of REC-7's "script-side
    prechecks cannot substitute for manager enforcement".

    THE CONTROL STORE IS OPENED READ-ONLY. This operation reads the host's
    record of the prior attempt and asks it nothing else; a surface that
    needed write access to the Worker Manager to admit a Job would be able to
    change the evidence it was judging. The EXCLUSION it needs is not write
    access -- it is `workspaces.hold_manager_instance`, which this composes
    as the ownership port and which a read-only handle takes exactly as a
    serving manager does, because the guard is a file lock beside the
    workspace root rather than a row in the database.
    """
    from tools.fresh_attempt_ports import (DeploymentBinding, HostExclusion,
                                           InstanceOwnership,
                                           WorkAuthorization, _agreeing,
                                           instance_identity)

    # EVERY STORE THIS COMMAND OPENS IS THE ONE THE INSTANCE OWNS. Review
    # R14: the first cut handed the `--control` operand to the host port as
    # the path that operand was supposed to be checked against, which
    # compares a name with itself. The instance's own layout says where its
    # four stores live; each operand is held to that before anything is
    # opened, so naming another deployment's store is a refusal rather than
    # a successful admission reading somebody else's history.
    taken.instance = _deployment_root(taken.instance)
    identity = instance_identity(taken.instance)
    _agreeing("job_store", taken.store, "Job store", identity)
    _agreeing("control_store", taken.control, "control store", identity)
    _agreeing("authority_store", taken.authority, "Authority store",
              identity)
    deployment = DeploymentBinding(taken.instance, stream=sys.stderr,
                                   identity=identity)
    with _job_store(taken, clock) as store:
        with ControlStore.open_readonly(taken.control,
                                        incarnation=taken.incarnation,
                                        clock=clock) as control:
            authorization = WorkAuthorization.opened(
                taken.authority, authority_uuid=taken.authority_uuid,
                route=_first_work_route(taken.route), identity=identity,
                producers=_producers_of(deployment.configuration()))
            # THE REFUSING READ-ONLY OPERATIONS OBJECT, which is `status`'s.
            # Deriving the prior Job's stage states is a READ, and handing
            # this operation something that could issue an offer would put a
            # capability inside an admission for nothing to use.
            return _emit(admit_fresh_attempt(
                store, _ReadOnly(control), prior_job_id=taken.prior_job,
                exclusion=HostExclusion(control, identity=identity),
                authorization=authorization,
                binding=deployment,
                ownership=InstanceOwnership.of(control,
                                               deployment.configuration(),
                                               identity=identity),
                job_id=taken.job_id, work_id=taken.work_id,
                submission_id=taken.submission_id, project_uuid=taken.project, source_commit=taken.source_commit), stream)


def _fresh_attempt_options(retrying):
    """The fresh-attempt operands: the old wire's and `run fresh-attempt R`'s alike."""
    retrying.add_argument("--prior-job", required=True,
                          help="the retained failed Job this repeats; its "
                               "submitted specification, limits and scope "
                               "are carried forward unchanged")
    retrying.add_argument("--control", required=True,
                          help="the Worker Manager control store, opened "
                               "READ-ONLY: a fresh attempt is refused unless "
                               "this host's own record shows every prior "
                               "runtime ceased and its resource returned, "
                               "and unknown refuses rather than proceeds")
    retrying.add_argument("--authority", required=True,
                          help="the Authority store whose Job this attempt "
                               "runs under; the prior Run's Job is reused "
                               "when it is open, which is what makes the "
                               "installed workers able to serve it")
    retrying.add_argument("--instance", required=True,
                          help="the deployment's state root, whose own "
                               "bootstrap prepares the additive Job binding "
                               "and whose selector is asked whether a worker "
                               "can serve each stage")
    retrying.add_argument("--route", default=None,
                          help="the route a Job is created under, used only "
                               "when the selected Job does not exist yet; "
                               "omitted, the deployment's own implementation "
                               "route, and an explicit route no configured "
                               "implementation worker handles is refused")
    retrying.add_argument("--job-id", default=None,
                          help="the fresh Job identity; derived from the "
                               "prior one when omitted, so no operator or "
                               "model has to invent a name")
    retrying.add_argument("--work-id", default=None,
                          help="the Job this attempt runs under; the prior "
                               "Job's when omitted")
    retrying.add_argument("--submission-id", default=None,
                          help="the submission identity; derived from the "
                               "fresh Job id when omitted")
    retrying.add_argument("--project", default=None, help="explicit registered project for an unbound historical root")
    retrying.add_argument("--source-commit", default=None, help="exact retained source commit")


def fresh_attempt_main(argv, *, clock=None, stream=None):
    """`run fresh-attempt R` (01L S6c): the old `manager fresh-attempt` wire's
    operands and operation, unchanged; the store triple that preceded the old
    verb is parsed beside the rest, and R arrives as --prior-job."""
    parser = command_errors.ArgumentParser(
        prog="job_manager fresh-attempt", description="Admit a fresh attempt at a Job whose execution failed.")
    _store_options(parser)
    _fresh_attempt_options(parser)
    taken = parser.parse_args(argv)
    return _fresh_attempt(taken, clock or _utc_clock(), stream if stream is not None else sys.stdout)


def _deployment_root(place):
    """09K: the deployment root an `--instance` names (`instance.destination_of`: an instance.json names its
    directory). Omitted -- the installed dispatcher hands every leaf its own instance (059, `command_errors.own_instance`),
    so only a release's command omits it -- refused naming --instance."""
    from tools import instance
    return instance.destination_of(instance.given(place))


def _instance_stores(taken):
    """059 (owner ruling 2026-12-16): the control and Authority stores are the
    instance's own. Omitted, each is derived from --instance; given, a value
    naming another store refuses, naming the instance's."""
    from tools import instance
    taken.instance = _deployment_root(taken.instance)
    places = instance.layout(os.path.realpath(str(taken.instance)))
    for name, place in (("control", "control_store"), ("authority", "authority_store")):
        given = getattr(taken, name)
        if given is None:
            setattr(taken, name, places[place])
        elif os.path.realpath(str(given)) != os.path.realpath(places[place]):
            raise ContractRefusal("refused", "precondition",
                                  "--" + name + " " + str(given) + " is not this instance's " + name + " store "
                                  + places[place] + "; omit --" + name + " (the instance's own is used)")


# 07U: the operator command being served that schedules a Run -- (its name, `again(added)` -> (argv, fill): the same
# command with `added` words) -- set by `job_command.run` and by this module run as a program; None for any other
# caller of this parser (a serving manager performing a recorded request, a test).
SCHEDULING_COMMAND = contextvars.ContextVar("scheduling_command", default=None)


def _create(taken, clock, stream):
    """W361912 / DESIGN SCH-1a: THE CLI REQUESTS THE OPERATION AND REPORTS IT.

    Everything this function decides is which owner each port reaches and how
    the operator's words become the resolver's own request document. It holds
    no rule about identity, uniqueness, replay, generation agreement,
    servability or binding recovery -- those belong to
    `creation.create_template_job` and are enforced inside this store's own
    lock and under this
    instance's own guard, which is REC-7's "script-side prechecks cannot
    substitute for manager enforcement".

    AND IT COMPOSES NO DIGEST. There is no operand here for an input digest, a
    policy digest, a profile name, a profile digest or a Work: every one of
    them is derived by `creation_ports.DeploymentDerivation` from the workers
    this instance installed. That absence is the feature -- SCH-1a's
    "Ordinary creation MUST NOT require operator-authored manifests or bespoke
    launch packets" is a statement about this argument list.

    THE CONTROL STORE IS OPENED READ-ONLY, as `fresh-attempt`'s is: a creation
    reads nothing of the Worker Manager's but the instance guard beside its
    workspace root, and a surface that needed write access to the Worker
    Manager to create a Job could change the evidence it was judging.
    """
    from baton_v12.job_manager import creation, creation_requests
    from baton_v12.worker_manager import workspaces

    _instance_stores(taken)
    command = SCHEDULING_COMMAND.get()
    if command is not None and taken.template is None:
        # 07U (owner ruling 2026-12-19): an operator's command scheduling a Run names its template; no default.
        # Read after the selector is normalized, so every spelling of the instance finds the same pool.
        from tools import job_command
        raise job_command.required_template(*command, taken.instance)
    request = _creation_request(taken)
    if taken.command == "start-work":
        from baton_v12.authority import Authority
        if not taken.work:
            raise ContractRefusal("refused", "precondition", "`job schedule` requires J")
        with Authority.open_readonly(taken.authority, expected_authority_uuid=taken.authority_uuid) as authority:
            # `--work` accepts the compact operator-facing Work ID beside the
            # full canonical identity. Resolved before anything is retained,
            # so both spellings of one selection are one request and every
            # durable receipt carries the canonical identity.
            taken.work = authority.resolve_work(taken.work)
            capture = authority.work_capture(taken.work)
        if capture is None or (taken.project is not None and taken.project != capture["project_uuid"]):
            raise ContractRefusal("refused", "precondition", "`job schedule` requires the captured project")
        request.update(schema=creation.START_REQUEST_SCHEMA, capture=capture, project_uuid=capture["project_uuid"])
        # 0AK: --source-base ready is an EXPLICIT choice, exclusive with the exact commit; neither is a default.
        if getattr(taken, "source_base", None) is not None:
            if taken.source_commit is not None:
                raise ContractRefusal("refused", "precondition", "`job schedule` takes --source-commit C or --source-base ready, not both")
            request["source_base"] = taken.source_base
        elif taken.source_commit is None:
            raise ContractRefusal("refused", "precondition", "`job schedule` requires --source-commit with an exact Git commit, "
                                  "or --source-base ready to take the declared base when its prerequisites are met")
        else:
            request["source_commit"] = taken.source_commit
    elif taken.source_commit is not None or getattr(taken, "source_base", None) is not None:
        raise ContractRefusal("refused", "precondition", "--source-commit and --source-base are for `job schedule J`")
    elif taken.work is not None:
        raise ContractRefusal("refused", "precondition", "an existing Job is scheduled with `job schedule J`, not created")
    place = {"instance": os.path.realpath(str(taken.instance)),
             "authority": os.path.realpath(str(taken.authority)),
             "route": taken.route}
    from tools.creation_ports import retain_request
    request, retained = retain_request(request, path=taken.request_file, place=place)
    print(f"Creation operands retained at {retained}", file=sys.stderr, flush=True)
    # BEFORE ANYTHING IS OPENED: a store that belongs to another deployment
    # is refused without being created, read or recorded into.
    _instance_of(taken, place)
    with _job_store(taken, clock) as store:
        request = _turn_replay(store, request)
        # A COMPLETED CREATION ANSWERS FIRST, whoever performed it -- and a
        # changed intent against one is refused here, by the creation's own
        # replay. This is also every Job created before requests existed.
        found, value = creation.recorded_creation(store, request)
        if found:
            return _emit(value, stream)
        # W386365 review R1: THE INTENT IS RECORDED BEFORE ANY GUARD IS
        # TRIED, on both paths. The request row is what reserves the Job
        # identity, so a second intent under it is refused here whether the
        # first is pending for a serving manager, being performed by another
        # command, or left behind by a manager that stopped.
        # The queue is a host mutation surface too; membership or request prose
        # cannot authenticate its caller. Recheck on the serving path as well.
        from tools import instance, project_catalog
        selector_path = instance.layout(place["instance"])["instance"]
        project_catalog._authenticate(instance.read(selector_path), selector_path)
        if "project_uuid" not in request:
            raise ContractRefusal("refused", "precondition", "new ordinary Jobs require --project UUID")
        if "capture" in request:
            # 0AK: a Job whose `--source-base ready` first Run still waits has no Run the Authority knows yet, so a
            # second schedule of it is refused here (its own exact repeat replays above or below).
            waiting = creation_requests.scheduled_for(store, request["capture"]["work_id"])
            if waiting is not None and waiting["job_id"] != creation.intent_of(request)["job_id"]:
                from tools import start_work
                raise start_work.waiting_refusal(taken.work, waiting, selector_path, "nothing was scheduled")
        prior = creation_requests.status(store, creation.intent_of(request)["job_id"])
        source = prior.get("source") if prior else None
        if source is None:
            from tools.creation_ports import NewJobBinding, WorkAuthorization, ProjectAdmission
            identity = _instance_of(taken, place)
            deployment = NewJobBinding(place["instance"], stream=sys.stderr, identity=identity)
            authorization = WorkAuthorization.opened(place["authority"], authority_uuid=taken.authority_uuid,
                route=_first_work_route(place["route"]), identity=identity,
                producers=_producers_of(deployment.configuration(), worker_id=request.get("implementation_worker")))
            try:
                admission = ProjectAdmission(place["instance"], authorization, deployment.configuration(), request)
                admission.validate(request["project_uuid"])
                # 0AK: a `--source-base ready` nomination takes its base later, once (`creation._nomination_source`).
                source = (None if "source_base" in request
                          else admission.nomination_source(request["source_commit"]) if "capture" in request
                          else deployment.source_binding(request["project_uuid"], admission.source))
            finally:
                authorization.dispose()
        held = dict(creation_requests.record(store, request, place, source=source), request=request)
        try:
            with ControlStore.open_readonly(taken.control,
                                            incarnation=taken.incarnation,
                                            clock=clock) as control:
                performed = _performed(taken, store, control, held, place)
            if performed is None:
                # 0AK: scheduled; it waits, and the serving manager (or this command again) takes the base later.
                return _waiting(stream, creation_requests.attempt_status(store, held["job_id"], held["request_id"], held["attempts"]),
                                taken.work, selector_path)
            # ONE RECEIPT ON EVERY PATH: the creation's own journalled answer,
            # which a retry, a serving manager and a replay all print.
            return _emit(creation.recorded_creation(store, request)[1],
                         stream)
        except workspaces.ManagerActive:
            # THIS INSTANCE'S MANAGER IS SERVING, and it is the one process
            # that may perform a creation's effects. It performs the request
            # just recorded; this command reports its answer.
            pass
        return _requested(taken, stream, store, request, held)


def _waiting(stream, held, work, selector_path):
    """0AK: the answer of a `job schedule J --source-base ready` that waits: nominated, its Run not yet created, why,
    and the commands (as data): `job status J` to read it, then the hold's fixes. Exit 0: the request is recorded
    and the serving manager performs it."""
    from tools import start_work
    hold = held.get("hold") or {}
    json.dump({"schema": PENDING_SCHEMA, "state": "waiting", "request_id": held["request_id"], "job_id": held["job_id"],
               "recorded_at": held["recorded_at"], "reason": hold.get("message"),
               "detail": "nominated: the first Run is created, from the project's declared base at that moment, when "
                         "the reason above clears; the serving manager asks again on every interval. Read it with "
                         "the Status command; nothing is created twice",
               "exits": [start_work.status_exit(work, selector_path), *(hold.get("exits") or [])]},
              stream, indent=2, ensure_ascii=False)
    stream.write("\n")
    return 0


def refusal_answer(refusal):
    """084E1 (084B2b review r1): THE RECORDED ANSWER of a refused creation request -- its category, code and message,
    and the fix commands the refusal carried (`exits`, as data), so the command that reads the answer back from a
    serving manager prints them too."""
    from baton_v12 import exits
    answer = {"category": getattr(refusal, "category", "refused"), "code": getattr(refusal, "code", "precondition"),
              "message": str(refusal)}
    carried = exits.exits_of(refusal)
    if carried:
        answer["exits"] = carried
    return answer


def answered_refusal(answer, message=None):
    """The refusal a recorded answer (`refusal_answer`) raises again (`creation_requests.answered_refusal`, the one
    reader, which a replaced attempt's receipt is raised through too)."""
    from baton_v12.job_manager import creation_requests
    return creation_requests.answered_refusal(answer, message)


def _performed(taken, store, control, held, place):
    """Perform ONE recorded request in this process, and answer it.

    The body of the stopped-manager path, and the serving manager's body for
    each pending request: the creation itself is `_created`, under the guard
    its own owner takes. The answer is recorded against the request that
    reserved the identity. A refusal is recorded and raised. Anything else
    leaves the request pending, which the same command -- or the next manager
    -- resumes.
    """
    from contextlib import ExitStack

    from baton_v12.job_manager import creation, creation_requests
    from baton_v12.worker_manager import workspaces
    from tools.creation_ports import BindingRefusal, ImplementationWorkerRequired, InstanceOwnership, NewJobBinding

    # Keep the instance guard through settlement. A delayed caller must check
    # its attempt again after acquiring the guard and before making any Work.
    with ExitStack() as stack:
        try:
            identity = _instance_of(taken, place)
            deployment = NewJobBinding(place["instance"], stream=sys.stderr, identity=identity)
            ownership = InstanceOwnership.of(control, deployment.configuration(), identity=identity)
            stack.enter_context(ownership.held())
            current = creation_requests.attempt_status(store, held["job_id"], held["request_id"], held["attempts"], place=place)
            if current["state"] == "refused":
                refusal = current["answer"]
                if refusal["code"] == ImplementationWorkerRequired.code:
                    raise ImplementationWorkerRequired(refusal["message"])
                raise answered_refusal(refusal)
            answer = _created(taken, store, control, held["request"], place, identity, deployment, ownership)
        except workspaces.ManagerActive:
            raise
        except creation.SourceBaseHeld as waiting:
            # 0AK: NOT AN ANSWER. A `--source-base ready` request that cannot take its base yet stays pending, its
            # hold saying why with the fix commands; the serving manager asks again each interval. None: no Job.
            from baton_v12 import exits
            if creation_requests.attempt_status(store, held["job_id"], held["request_id"], held["attempts"], place=place)["state"] == "pending":
                creation_requests.hold(store, held, code=waiting.code, message=str(waiting), exits=exits.exits_of(waiting))
            return None
        except (ContractRefusal, BindingRefusal) as refusal:
            # If replaced, report this attempt's recorded refusal, leaving
            # the next attempt free to proceed.
            current = creation_requests.attempt_status(store, held["job_id"], held["request_id"], held["attempts"], place=place)
            if current["state"] == "pending":
                creation_requests.settle(store, held, "refused", refusal_answer(refusal))
            raise
        creation_requests.settle(store, held, "created", {
            "job_id": answer["job_id"],
            "operation_id": creation.create_operation_id(answer["job_id"])})
        return answer


def _created(taken, store, control, request, place, identity, deployment, ownership):
    """One ordinary creation, performed by THIS process under the guard.

    The command's body when no manager serves, and the serving manager's body
    for a recorded request (W386365). One composition of the four owner ports
    for both, so a request is performed exactly as the command would have.
    """
    from tools.creation_ports import DeploymentDerivation, WorkAuthorization, ProjectAdmission

    derivation = DeploymentDerivation(place["instance"], identity=identity)
    authorization = WorkAuthorization.opened(
        place["authority"], authority_uuid=taken.authority_uuid,
        route=_first_work_route(place["route"]), identity=identity,
        producers=_producers_of(deployment.configuration(), worker_id=request.get("implementation_worker")))
    try:
        return create_template_job(
            store, _ReadOnly(control), request=request,
            derivation=derivation, authorization=authorization,
            binding=deployment,
            ownership=ownership,
            project_admission=ProjectAdmission(place["instance"], authorization, deployment.configuration(), request))
    finally:
        # A SERVING MANAGER PERFORMS MANY OF THESE, so the Authority handle
        # this one opened is given back rather than left to process exit.
        authorization.dispose()


def _instance_of(taken, place):
    """The instance a creation names, with every store operand held to it.

    Review R14's rule, in one place for the command and for the serving
    manager performing a recorded request: the instance's own layout says
    where its stores live, and each operand is compared against that rather
    than against itself.
    """
    from tools.creation_ports import agreeing, instance_identity

    identity = instance_identity(place["instance"])
    agreeing("job_store", taken.store, "Job store", identity)
    agreeing("control_store", taken.control, "control store", identity)
    agreeing("authority_store", place["authority"], "Authority store",
             identity)
    return identity


# W386365: what `create` answers when the serving manager has not answered a
# recorded request yet, and the exit status that says so.
PENDING_SCHEMA = "baton.v12.template-job.creation-pending/1"
PENDING_EXIT = 3
REQUEST_WAIT_SECONDS = 30
_REQUEST_POLL_SECONDS = 0.2


def _requested(taken, stream, store, request, held):
    """Report the serving manager's answer to a recorded request.

    THE COMMAND PERFORMS NOTHING HERE. The request is already recorded; the
    manager that holds the instance creates the Job. `--no-wait` reports the
    recorded request at once, without reading whether it has been answered
    yet, so what it returns does not depend on how fast the manager is.
    """
    import time

    from baton_v12.job_manager import creation, creation_requests

    started = time.monotonic()
    waited = 0.0
    while not taken.no_wait:
        held = creation_requests.attempt_status(store, held["job_id"], held["request_id"], held["attempts"])
        if held["state"] == "created":
            return _emit(creation.recorded_creation(store, request)[1], stream)
        if held["state"] == "pending" and held.get("hold") and "source_base" in request:
            # 0AK: the serving manager holds it until its base can be taken.
            from tools import instance
            return _waiting(stream, held, taken.work, instance.layout(os.path.realpath(str(taken.instance)))["instance"])
        if held["state"] == "refused":
            from tools.creation_ports import ImplementationWorkerRequired

            answer = held["answer"]
            if answer["code"] == ImplementationWorkerRequired.code:
                raise ImplementationWorkerRequired(answer["message"])
            raise answered_refusal(answer, f"the serving manager refused creation request "
                                           f"{held['request_id']}: {answer['message']}")
        waited = time.monotonic() - started
        if waited >= taken.wait_seconds:
            break
        time.sleep(_REQUEST_POLL_SECONDS)
    json.dump({"schema": PENDING_SCHEMA, "state": "pending",
               "request_id": held["request_id"], "job_id": held["job_id"],
               "recorded_at": held["recorded_at"],
               "waited_seconds": round(waited, 3),
               "detail": "this instance's manager is serving and performs "
                         "the creation; the request is recorded and not yet "
                         "answered. Run the same command again to read its "
                         "status; nothing is created twice"},
              stream, indent=2, ensure_ascii=False)
    stream.write("\n")
    return 0 if taken.no_wait else PENDING_EXIT


def _turn_replay(store, request):
    """Job 0A9 (round 5, C-a): a creation with no stated ceiling and one stating this build's default
    (`execution_limits.boundary_default`) run the same provider turn. When this store already records the other of
    the two forms under the request's Job identity (completed or pending), that recorded form is the request, so a
    retry that states (or omits) the value the original took replays it exactly; otherwise `request` as it is."""
    from baton_v12.job_manager import creation, creation_requests, execution_limits
    if "control" in request:
        return request
    limits = dict(request.get("overrides", {}).get("execution_limits", {}))
    turn, build = limits.pop("provider_turn_seconds", None), execution_limits.boundary_default("provider_turn")
    if turn not in (None, build):
        return request
    limits.update({} if turn is not None else {"provider_turn_seconds": build})
    overrides = {key: value for key, value in request.get("overrides", {}).items() if key != "execution_limits"}
    overrides.update({"execution_limits": limits} if limits else {})
    other = {key: value for key, value in request.items() if key != "overrides"}
    other.update({"overrides": overrides} if overrides else {})
    asked = creation.intent_of(other)
    held = creation.created_job_of(store, asked["job_id"]) or creation_requests.status(store, asked["job_id"])
    recorded = held and (held.get("request_digest") or (held.get("acceptance") or {}).get("request_digest"))
    return other if recorded == asked["request_digest"] else request


def _creation_request(taken):
    """The operator's words, as the resolver's own request document.

    NOT A SECOND SCHEMA AND NOT A MANIFEST. This builds exactly
    `baton.v12.job-template-request/1` -- the document W361910's accepted
    resolver already owns member by member -- plus the `source_selection` and
    `task.task_id` members a creation adds. Reading an acceptance criterion or
    a statement from a file is deliberately NOT offered: a document an
    operator authors beside the command is the packet this operation exists to
    remove, and a criterion long enough to need a file is one the Work's own
    dossier should be carrying.
    """
    request = {"schema": templates.REQUEST_SCHEMA,
               "task": {"task_id": taken.task,
                        "statement": taken.statement},
               "source_selection": taken.source,
               "scope": {"work": list(taken.work_scope),
                         "tests": list(taken.test_scope or ())},
               "acceptance": list(taken.acceptance)}
    if getattr(taken, "project", None) is not None:
        from baton_v12.job_manager.creation import PROJECT_REQUEST_SCHEMA
        request["schema"] = PROJECT_REQUEST_SCHEMA
        request["project_uuid"] = taken.project
    if getattr(taken, "route", None) is not None:
        request["work_route"] = taken.route
    if getattr(taken, "implementation_worker", None) is not None:
        request["implementation_worker"] = taken.implementation_worker
    for role in ("design", "implementation", "review"):
        names = getattr(taken, role + "_profile", None)
        if names:
            request.setdefault("eligible_profiles", {})[role] = names
    if getattr(taken, "provider_diversity", None) is not None:
        request["provider_diversity"] = taken.provider_diversity
    if getattr(taken, 'verification_profile', None) is not None:
        request['schema'] = request['schema'].rsplit('/', 1)[0] + '/2'
        request['verification_profile'] = {'name': taken.verification_profile}
        if taken.verification_profile_revision is not None:
            request['verification_profile']['revision'] = taken.verification_profile_revision
    elif getattr(taken, 'verification_profile_default', False):
        request['schema'] = request['schema'].rsplit('/', 1)[0] + '/2'
    elif getattr(taken, 'verification_profile_revision', None) is not None:
        raise ContractRefusal('refused', 'schema', 'revision requires --verification-profile')
    if taken.template is not None:
        request["template"] = templates.version_named(taken.template)
    if taken.job_id is not None:
        request["task"]["job_id"] = taken.job_id
    if taken.submission_id is not None:
        request["task"]["submission_id"] = taken.submission_id
    limits = {}
    # Job 0A9: omitted (and no control profile, which pins its own), the instance's default ceiling (`pool
    # set-provider-turn`), recorded as this Run's own setting; a retry stating the value the original took replays
    # it (`_turn_replay`).
    turn = taken.provider_turn_seconds
    if turn is None and taken.control_profile is None and getattr(taken, "instance", None) is not None:
        from tools import pool_apply
        turn = pool_apply.provider_turn_of(os.path.realpath(str(taken.instance)))
    if turn is not None:
        limits["provider_turn_seconds"] = turn
    if taken.verification_command_seconds is not None:
        limits["verification_command_seconds"] = \
            taken.verification_command_seconds
    # PRESENT ONLY WHEN THE OPERATOR STATED ONE. An absent override and an
    # empty one are different intents to the resolver, and inventing the
    # member for a caller who configured nothing would give every Job a `/2`
    # submission identity -- which is the distinction `documents._job` keeps.
    if limits:
        request["overrides"] = {"execution_limits": limits}
    # W383217: THE CONTROL PROFILE, stated by name and recorded as the
    # request's own visible selection; absent, the Job is admitted under no
    # finite control, exactly as before.
    if taken.control_profile is not None:
        request["control"] = {"profile": taken.control_profile}
    # W321608: THE FOCUSED VERIFICATION A DEFINED JOB NAMES, one argument
    # word per operand, exactly as the worker will run it over the candidate;
    # absent, the deployment's installed verification travels as before.
    verification = getattr(taken, "verification", None)
    if verification:
        request["verification"] = list(verification)
    # W29401: THE WORK LABELS THIS CREATION STATES, present ONLY when the
    # operator stated one -- the `verification` rule above, for the same
    # reason. An absent member and an empty one are different intents: absent
    # is "this creation says nothing about labels", which is what every
    # creation before this option meant and still means, and an empty list
    # would be a caller asking for a set.
    labels = getattr(taken, "label", None)
    if labels:
        request["labels"] = list(labels)
    return request


def _status(taken, clock, stream):
    # W85500 review 2026-09-04T14-27-54Z [P1]: AN EXPLICIT REQUEST IS NEVER
    # SILENTLY DOWNGRADED.
    #
    # `--observe` reconstructs this attempt's launch and exchange files, and
    # `launch.adopt` needs the workspace group the CONTROL STORE holds -- so
    # there is nothing an observation factory can read without one. The earlier
    # form returned `Unobserved()` before it looked at the operand at all, so
    # an operator who asked for observation got a successful run, `exchange:
    # null`, and no indication whatever that the request had not been
    # performed. That is the same shape as the defect this Work exists to
    # correct: a surface reporting an absence it never went to look for.
    #
    # REFUSED RATHER THAN QUIETLY HONOURED SOME OTHER WAY. The operand names a
    # deployment factory; making it work without a control store would mean
    # inventing a second composition nobody reviewed.
    if taken.observe is not None and taken.control is None:
        raise SystemExit(
            "--observe reconstructs this attempt's durable launch and "
            "exchange files and needs --control to do it: the workspace group "
            "it adopts against lives in the Worker Manager control store. "
            "Rerun with --control, or drop --observe and accept "
            "`exchange: null`, which means nobody looked.")
    from baton_v12.job_manager import project_views
    from tools import job_status
    factory = None if taken.observe is None else lambda jobs, control: _observation_from(taken.observe, jobs, control)
    # 07F (R1): the publisher's read is THE status read (`job_status.read`), over the stores named here.
    settings = dict(BATON_V12_JOB_STORE=taken.store, BATON_V12_AUTHORITY_UUID=taken.authority_uuid, BATON_V12_CONTROL_STORE=taken.control)
    if getattr(taken, "deployment", None):
        # 092 M4: the deployment configuration, so this read is direct status's: its instance and mailbox too.
        settings["BATON_V12_STAGE_EXECUTION_CONFIG"] = taken.deployment

    def read(warm=None):
        # 047c: ONE INSTANT FOR THE WHOLE READ. Every stamp the document carries
        # (its own `observed_at`, the catalog's, the admission report's, each
        # store's `_now()`) is this one, so the publisher's re-render of an
        # unchanged store can move them all to its new instant together.
        instant = clock()
        document = job_status.read(settings, clock=lambda: instant, warm=warm, observe=factory,
                                   incarnation=taken.incarnation, authority_store=taken.authority_store)
        try:
            return project_views.select(document, taken.project)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    if not taken.serve_reads:
        return _emit(read(), stream)
    return _serve_reads(read, stream)


def _serve_reads(read, stream, requests=None):
    """04B: the publisher's WARM status reader -- one process, many reads.

    One request per line on stdin, `read <path>`: the document is written
    compact to `<path>` (a file the publisher owns) and `done` is answered on
    its own line; a read that fails answers `failed <reason>` and the reader
    goes on (the publisher retries; a refusal is never kept). End of input
    ends the reader. Between reads it keeps `reading.WarmReads` -- held
    read-only connections proving each snapshot's store version, and the
    memos keyed on it -- so an unchanged ended attempt is derived once, not
    on every read, while a live one is derived on every read.
    """
    import gc
    from baton_v12.job_manager.reading import WarmReads
    warm = WarmReads()
    requests = sys.stdin if requests is None else requests
    try:
        for line in requests:
            verb, _, place = line.strip().partition(" ")
            if verb != "read" or not place:
                stream.write("failed unknown request\n")
                stream.flush()
                continue
            try:
                document = read(warm)
                with open(place, "w", encoding="utf-8") as handle:
                    json.dump(document, handle, separators=(",", ":"), ensure_ascii=False)
                answer = "done"
            except (Exception, SystemExit) as exc:          # noqa: BLE001 -- answered, never kept
                answer = "failed " + (type(exc).__name__ + ": " + str(exc)).replace("\n", " ")
            document = None
            gc.collect()
            stream.write(answer + "\n")
            stream.flush()
    finally:
        warm.close()
    return 0


def _observation_from(name, store, control):
    """Import exactly the observation factory the operator named.

    Separate from `_operations_from` because the two are different authorities
    and reusing one name for both would let a `status --observe` be handed a
    serving factory -- which opens an Authority session and carries mint,
    dispatch, ending and pass capabilities that a read must not hold.
    """
    if ":" not in name:
        raise SystemExit(
            f"--observe names an observation factory as module:attribute; "
            f"this is {name!r}")
    where, _, attribute = name.partition(":")
    factory = getattr(importlib.import_module(where), attribute)
    return factory(store, control)


def _operations_from(name, store, control):
    """Import exactly the deployment factory the operator named.

    `module:attribute`, and nothing is searched for. A tool that guessed at a
    factory would be choosing which authority the manager acts under.
    """
    if ":" not in name:
        raise SystemExit(
            f"--operations names a deployment factory as module:attribute; "
            f"this is {name!r}")
    where, _, attribute = name.partition(":")
    factory = getattr(importlib.import_module(where), attribute)
    return factory(store, control)


def _release(operations, stream):
    """Give a factory-owned object back whatever it opened, exactly once.

    W76207: a production factory opens an Authority, a credential home and a
    launch home that the two stores' context managers know nothing about, so
    a serve that returned or failed simply leaked them. The factory owns those
    handles, so the factory's object is asked to close them -- this tool does
    not go looking for what they were.

    OPTIONAL BY DESIGN AND SILENT WHEN ABSENT. Most operations objects hold
    nothing to release; requiring the member would make every deployment
    declare a teardown it does not need. A failure while releasing is reported
    and not raised: it must not replace the outcome the run already reached,
    and it must not stop the remaining handles from being released.
    """
    close = getattr(operations, "close", None)
    if close is None:
        return None
    try:
        close()
    except BaseException as failure:
        print(f"the deployment's operations did not release cleanly: "
              f"{type(failure).__name__}: {failure}", file=stream)
    return None


STACK_SAMPLES = "BATON_V12_STACK_SAMPLES"
STACK_SAMPLE_SECONDS = "BATON_V12_STACK_SAMPLE_SECONDS"


def _serving_marks(store, control):
    """047b: both stores' change marks (the Job store's less its benign clock
    delta), or `None` when either is unreadable or inside a transaction."""
    from baton_v12.job_manager import projection_cache
    if getattr(store._connection, "in_transaction", False) or getattr(control._connection, "in_transaction", False):
        return None
    jobs, held = projection_cache.store_watermark(store), projection_cache.connection_watermark(control._connection)
    return None if jobs is None or held is None else (jobs, held)


class _QuietPoll:
    """047: the serving wait's request poll, gated on the store's watermark.

    Every predicate the poll runs reads only this store, so while its
    `(data_version, total_changes)` stands where the last all-false answer
    was read, the answer is still false and nothing is scanned. Any commit --
    a CLI request from another process moves `data_version`, this process's
    own writes move `total_changes` -- runs the predicates on the next poll.
    A store whose watermark is unreadable is asked every time.
    """

    def __init__(self, store, predicate):
        self._store, self._predicate, self._quiet = store, predicate, None

    def forget(self):
        self._quiet = None

    def __call__(self):
        from baton_v12.job_manager import projection_cache
        connection = self._store._connection
        if getattr(connection, "in_transaction", False):
            # 047 review: an open transaction's mark can be rolled back to.
            self._quiet = None
            return bool(self._predicate())
        mark = projection_cache.connection_watermark(connection)
        if mark is not None and mark == self._quiet:
            return False
        found = bool(self._predicate())
        self._quiet = None if found else mark
        return found


def _stack_sampler(environ=None, *, thread_id=None):
    """047: OPT-IN in-process stack sampling of the serving thread; off by default.

    With `BATON_V12_STACK_SAMPLES=<file>` set, a daemon thread samples the
    serving thread's Python stack every `BATON_V12_STACK_SAMPLE_SECONDS`
    (default 0.05) and rewrites `<file>` about every 10 s with folded stacks
    (`frame;frame;... count`, flamegraph input) plus a header naming the
    sample count and interval. Nothing is written, and no thread runs, when
    the variable is unset. It reads only interpreter frames: no store, no
    credentials, no arguments or locals. Answers the thread (or `None`).
    """
    import os
    import sys
    import threading
    import time
    environ = os.environ if environ is None else environ
    path = environ.get(STACK_SAMPLES)
    if not path:
        return None
    interval = float(environ.get(STACK_SAMPLE_SECONDS) or 0.05)
    target = threading.get_ident() if thread_id is None else thread_id
    counts = {}
    stop = threading.Event()

    def flush(taken):
        lines = ["# baton-v12 stack samples: %d samples at %.3fs" % (taken, interval)]
        lines.extend("%s %d" % (stack, count) for stack, count in sorted(counts.items(), key=lambda one: -one[1]))
        temporary = path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
        os.replace(temporary, path)

    def run():
        taken, flushed = 0, time.monotonic()
        while not stop.wait(interval):
            frame = sys._current_frames().get(target)
            if frame is None:
                break
            names = []
            while frame is not None:
                code = frame.f_code
                names.append("%s:%s:%d" % (os.path.basename(code.co_filename), code.co_name, frame.f_lineno))
                frame = frame.f_back
            key = ";".join(reversed(names))
            counts[key] = counts.get(key, 0) + 1
            taken += 1
            if time.monotonic() - flushed >= 10:
                flush(taken)
                flushed = time.monotonic()
        flush(taken)

    thread = threading.Thread(target=run, name="baton-stack-sampler", daemon=True)
    thread.stop = stop
    thread.start()

    def final():
        # 047 review: the last samples are flushed at exit, not lost with the daemon.
        stop.set()
        thread.join(timeout=5)
    import atexit
    atexit.register(final)
    thread.final = final
    return thread


def _serve(taken, clock, stream):
    import signal
    import time

    _stack_sampler()
    with _job_store(taken, clock) as store:
        with ControlStore.open(taken.control, incarnation=taken.incarnation,
                               clock=clock) as control:
            # CONSTRUCTION IS INSIDE THE RELEASE, and review [P1] is why the
            # earlier version's comment was a claim the code did not keep: the
            # call sat in FRONT of the `try`, so a factory that opened an
            # Authority and then failed on its next operand returned nothing
            # for `_release` to close.
            #
            # WHAT THIS CAN AND CANNOT DO, stated because the difference
            # matters. It guarantees that an object the factory RETURNED is
            # always released, however this block leaves. It cannot release
            # handles a factory took and then abandoned by raising -- nothing
            # here ever saw them -- so a factory that acquires more than one
            # resource owns cleaning up its own partial construction, and this
            # tool holds it to that rather than pretending to do it for it.
            operations = None
            try:
                operations = _operations_from(taken.operations, store,
                                              control)
                # W183883 REVIEW 2026-09-16T06-00-07Z [C3]: THE SERVING
                # ACKNOWLEDGEMENT, and this is the only place that can give
                # one. `stage_execution.observation_from` builds a reader out
                # of a held configuration; `operations_from` opens the
                # Authority, mints and authorizes five sessions, runs three
                # worker preflights, opens the integration store and activates
                # the pool. So a status document published by the OBSERVER
                # says nothing about whether a serving process initialized --
                # a manager stopped before initialization coexists happily
                # with an observer reading a valid empty store, which is
                # exactly what a stopped process proved. The loop therefore
                # says so itself, once, after initialization and before it
                # serves anything.
                #
                # ON STDERR. Stdout is this tool's machine-readable report, and
                # a diagnostic line in front of it would not be one. Nothing
                # else about this command changes.
                print(f"serving initialization complete: "
                      f"incarnation={taken.incarnation!r} "
                      f"operations={taken.operations!r}",
                      file=sys.stderr, flush=True)
                # Job 04C: ENDED ATTEMPTS' CREDENTIALS GO AT STARTUP, decided
                # by the control store; a live attempt's slot is kept.
                from tools import credential_sweep
                credential_sweep.serving_sweep(control, getattr(operations, "configuration", {}))
                # 092 M1 (r1 C-a): A TEAM WITH MAIL SET UP IS REGISTERED WHEN ITS MANAGER STARTS, idle or not.
                from tools import mail_command
                mail_command.serving_registration()
                running = [True]

                def stop(number, frame):
                    # POLITE, AND ONCE. The tick in flight finishes and its
                    # receipts are written; a loop that died mid-act would
                    # leave exactly the performed-but-unrecorded window
                    # reconciliation exists to close, for no reason.
                    running[0] = False

                signal.signal(signal.SIGINT, stop)
                signal.signal(signal.SIGTERM, stop)
                if taken.once:
                    return _emit(reconcile(store, operations, now=clock()),
                                 stream)
                from baton_v12.job_manager import creation_requests, owner_phase_start, owner_settlement, manual_takeover, start_withdrawal, request_acceptance, recovery_admission
                from tools import mail_intake

                admission_seen = [([], [])]

                def admission_signal():
                    configuration = getattr(operations, "configuration", {})
                    return _admission_signal(store, configuration)

                def _found():
                    return _asked()

                asked = _QuietPoll(store, _found)

                def _asked():
                    from baton_v12.job_manager import admission_drain
                    return bool(admission_drain.pending_execution_resumes(store)) or bool(admission_drain.pending_lossless_stops(store)) or bool(admission_drain.pending_stops(store)) or bool(start_withdrawal.queued(store)) or bool(manual_takeover.queued(store)) or admission_signal() != admission_seen[0] or bool(owner_phase_start.queued(store)) or bool(owner_settlement.queued(store))

                class Asked(Exception):
                    """A creation request arrived while the loop waited."""

                def wait(seconds):
                    # W386365: A RECORDED CREATION REQUEST ENDS THE WAIT, so
                    # an operator's `create` is answered within a moment
                    # rather than after the next tick's sweep. It leaves the
                    # loop FROM ITS WAIT -- between two sweeps, with nothing
                    # in flight -- and the loop is entered again once the
                    # request is answered. Nothing else about the cadence
                    # moves: with no request this sleeps the whole interval,
                    # in slices short enough to notice one or a stop.
                    ends = time.monotonic() + seconds
                    while running[0]:
                        left = ends - time.monotonic()
                        if left <= 0:
                            # 092 M2: AND MAIL WAITING (end of the interval only, never in the quick poll).
                            if creation_requests.has_pending(store) or request_acceptance.pending(store) or recovery_admission.pending(store) or mail_intake.pending():
                                raise Asked()
                            return
                        time.sleep(min(_REQUEST_POLL_SECONDS, left))
                        if asked():
                            raise Asked()
                # W275774: AND THE EXPIRY PASS IS SUPPLIED, not defaulted away.
                # A deployment whose factory composes its own pass wins, because it
                # may know more about its adapters than this tool does; otherwise
                # this tool's own lean pass is used.
                report = {"observed_at": clock(), "acts": []}
                left = [None]  # 047b: both stores' marks when the loop last left
                reconcile_first = True
                while True:
                    try:
                        report = serve(
                            store, operations, clock=clock, sleep=wait, reconcile_first=reconcile_first,
                            should_continue=lambda: running[0], interval=taken.interval,
                            reclaim=getattr(operations, "reclaim", None)
                            or _reclaiming(control, taken.engine,
                                           _engine_runner,
                                           taken.custodian_image))
                    except Asked:
                        left[0] = _serving_marks(store, control)
                    if not running[0]:
                        return _emit(report, stream)
                    # W386365: THE SOLE MANAGER PERFORMS WHAT WAS ASKED OF
                    # ITS INSTANCE, between two runs of the loop and never
                    # inside a sweep.
                    from tools import admission_control
                    admission_control.answer_stop_requests(store, control)
                    admission_control.answer_lossless_requests(store, control, resume=True)
                    if admission_control.answer_lossless_requests(store, control):
                        return _emit(report, stream)
                    from tools import manual_takeover as takeover_command
                    takeover_command.answer_requests(store, control, clock=clock)
                    from tools import start_withdrawal as withdrawal_command
                    withdrawal_command.answer_requests(store, control, clock=clock)
                    from tools import owner_phase_start as start_command
                    start_command.answer_requests(store, control, clock=clock)
                    from tools import owner_settlement as settlement_command
                    settlement_command.answer_requests(store, control, clock=clock)
                    # Job 04C: and after the owner's endings just answered.
                    credential_sweep.serving_sweep(control, getattr(operations, "configuration", {}))
                    configuration = getattr(operations, "configuration", {})
                    root = str(Path(configuration["state_root"]).parent) if configuration.get("state_root") else None
                    ownership = _answer_requests(taken, store, control, instance_id=root)
                    # 092 M2: each waiting message recorded on its conversation Job (one transaction each).
                    mail_intake.serving_intake(clock=clock)
                    admission_seen[0] = admission_signal()
                    asked.forget()  # 047: the remembered quiet answer compared the previous signal
                    # 047b: RECONCILE ON RE-ENTRY ONLY WHEN SOMETHING MOVED. An
                    # early wake whose answers wrote nothing (a request still
                    # pending, unanswerable yet) re-entered with a full
                    # recovery pass on every tick.
                    marks = _serving_marks(store, control)
                    reconcile_first = ownership is not None or marks is None or marks != left[0]
                    if ownership is None:
                        continue
                    # A CREATED JOB IS ADOPTED WITHOUT THE PROCESS ENDING. A
                    # composition reads its Job bindings, mints its receipt
                    # sessions and builds its workers once, so the operations
                    # are released and composed again from the configuration
                    # the creation just published -- the path a restart takes
                    # -- while a borrow of the instance guard spans both, so
                    # the guard is never free in between. `operations` is
                    # cleared first: a composition that refuses leaves nothing
                    # for the release below to close twice.
                    with ownership.held():
                        held, operations = operations, None
                        _release(held, stream)
                        operations = _operations_from(taken.operations,
                                                      store, control)
                    print(f"serving initialization complete: "
                          f"incarnation={taken.incarnation!r} "
                          f"operations={taken.operations!r} (adopted a "
                          f"created Job)", file=sys.stderr, flush=True)
            finally:
                if operations is not None:
                    _release(operations, stream)


def _admission_signal(store, configuration):
    """Wake for changed intake, not for an unchanged held row.

    Drain holds no intake under the 00W ruling; held first dispatches are
    re-evaluated by the periodic sweep, whose reservation transaction reads
    the drain epoch directly.
    """
    from baton_v12.job_manager import creation_requests, request_acceptance, recovery_admission
    creations = creation_requests.pending(store)
    documents = request_acceptance.pending(store)
    recoveries = recovery_admission.pending(store)
    identities = ([('creation', item['request_id'], item['attempts']) for item in creations]
                  + [('document', item['request_id']) for item in documents]
                  + [('recovery', item['operation_id']) for item in recoveries])
    return identities, []


def _answer_requests(taken, store, control, *, instance_id=None):
    """Perform every recorded creation request. Answers the instance's
    ownership port when a Job was created, and `None` otherwise.

    W386365. THIS PROCESS HOLDS THE INSTANCE, so `create_template_job`'s
    guard is borrowed from the hold it already has and no second manager
    exists at any point. Each request is performed exactly as the command
    would have performed it (`_created`) and its answer or its refusal is
    recorded against the request. A refusal is an ANSWER: the manager keeps
    serving, and the operator reads why.

    The caller adopts a created Job by composing its operations again under
    the port answered here.
    """
    from baton_v12.job_manager import creation_requests
    from tools.creation_ports import (BindingRefusal, InstanceOwnership,
                                      NewJobBinding, instance_identity)

    adopted = None
    from baton_v12.job_manager import request_acceptance, recovery_admission
    queue = []
    for current in request_acceptance.pending(store):
        accepted = current["acceptance"]
        if accepted["workflow"] == request_acceptance.MANUAL_WORKFLOW or accepted["workflow"].startswith("baton.v12.job-submission/"):
            queue.append((accepted["sequence"], accepted["request_id"], "document", current))
    for held in creation_requests.pending(store):
        operation = f"{creation_requests.REQUEST_KIND}:{held['request_id']}:{held['attempts']}"
        row = store._connection.execute("SELECT rowid FROM operations WHERE operation_id=?", (operation,)).fetchone()
        queue.append((row[0], held["request_id"], "creation", held))
    for held in recovery_admission.pending(store):
        queue.append((held["acceptance_sequence"], held["operation_id"], "recovery", held))
    for sequence, request_id, kind, held in sorted(queue, key=lambda row: row[:2]):
        try:
            if kind == "document":
                accepted = held["acceptance"]
                answer = _document_request(taken, store, control, accepted["intent"], request_id=accepted["request_id"],
                    project_uuid=accepted["project_uuid"], source_commit=accepted["source_commit"],
                    root=accepted["instance_id"], route=accepted["scope"]["route"],
                    manual_container=accepted["workflow"] == request_acceptance.MANUAL_WORKFLOW)
                if request_acceptance.status(store, request_id)["state"] == "admitted":
                    adopted = dict(instance=accepted["instance_id"])
            elif kind == "recovery":
                association = recovery_admission.association_of(store, request_id)
                if association is None:
                    if instance_id is None:
                        continue  # No declared host endpoint; retain the request.
                    association = dict(instance_id=instance_id)
                answer = _perform_recovery_request(taken, store, control, held, association)
                if answer.get("state") != "held-association":
                    adopted = dict(instance=association["instance_id"])
            else:
                if _performed(taken, store, control, held, held["place"]) is not None:
                    adopted = held["place"]  # 0AK: a held `--source-base ready` request created nothing to adopt
        except (ContractRefusal, BindingRefusal) as refusal:
            # An eligibility hold never consumes the acceptance or starves
            # another request. The owning admission retains any partial effect.
            if kind == "document":
                if request_acceptance.status(store, request_id)["state"] not in ("refused", "admitted", "withdrawn"):
                    request_acceptance.observation(store, request_id, "held-eligibility", reason=dict(code=refusal.code, message=str(refusal)))
            elif kind == "creation":
                if creation_requests.status(store, held["job_id"])["state"] == "pending":
                    creation_requests.hold(store, held, code=getattr(refusal, "code", "precondition"), message=str(refusal))
            else:
                recovery_admission.observe_hold(store, held, code=refusal.code, message=str(refusal))
            print(f"admission request {request_id} held: {refusal}", file=sys.stderr, flush=True)
        except Exception as fault:
            import traceback
            traceback.print_exc(file=sys.stderr)
            message = (f"the creation stopped on an unexpected fault ({type(fault).__name__}: {fault}). "
                       "Whatever it had already published remains; run the same command again to resume it")
            if kind == "creation":
                creation_requests.settle(store, held, "refused", dict(category="ambiguous", code="operation", message=message))
            elif kind == "document":
                request_acceptance.observation(store, request_id, "held-eligibility", reason=dict(code="operation", message=message))
            else:
                recovery_admission.observe_hold(store, held, code="operation", message=message)
    if adopted is None:
        return None
    identity = instance_identity(adopted["instance"])
    return InstanceOwnership.of(control, NewJobBinding(adopted["instance"], stream=sys.stderr,
        identity=identity).configuration(), identity=identity)


def _perform_recovery_request(taken, store, control, held, association):
    from tools.fresh_attempt_ports import DeploymentBinding, HostExclusion, InstanceOwnership, WorkAuthorization, instance_identity
    from baton_v12.job_manager import fresh_attempt, retained_recovery
    identity = instance_identity(association["instance_id"])
    if held.get("recovery_kind") == "publication":
        from tools import publication_decision
        from baton_v12.job_manager import publication_recovery
        ports = publication_decision.owners(dict(instance=identity["root"], job_store=store.database,
            control=control.database, control_handle=control, authority=identity["authority_store"],
            authority_uuid=store.authority_uuid, participant=None, stream=sys.stderr))
        try:
            return publication_recovery.admit_publication(store, control, decision_id=held["decision_id"],
                **{key: ports[key] for key in ("exclusion", "authorization", "binding", "ownership", "host", "source", "ending")}, now=store._now())
        finally:
            ports["release"]()
    deployment = DeploymentBinding(identity["root"], stream=sys.stderr, identity=identity)
    configuration = deployment.configuration()
    authorization = WorkAuthorization.opened(identity["authority_store"], authority_uuid=store.authority_uuid,
        route=association.get("work_route"), identity=identity, producers=_producers_of(configuration))
    try:
        operands = dict(exclusion=HostExclusion(control, identity=identity), authorization=authorization,
            binding=deployment, ownership=InstanceOwnership.of(control, configuration, identity=identity))
        if "decision_id" in held:
            return retained_recovery.admit_successor(store, control, decision_id=held["decision_id"], now=store._now(), **operands)
        return fresh_attempt.admit(store, _ReadOnly(control), prior_job_id=held["prior_job_id"], job_id=held["job_id"],
            work_id=held["work_id"], submission_id=held["submission_id"], **operands)
    finally:
        authorization.dispose()


def _first_work_route(named):
    """The route a FIRST Work is created on: the operator's explicit one, or
    the deployment's own implementation route.

    W321608 (native-labels-3): this used to default to a fixture's spelling,
    `baton.impl`, while `bootstrap` registers a deployment's implementation
    workers on its own `ROUTES["implementation"]` -- and an idle instance's
    first `create` makes the derived Work BEFORE the binding runs, so the
    Work landed on a route nobody handled and its first claim refused. The
    deployment's naming is the one source; the operand remains for a
    deployment that deliberately routes elsewhere, and `WorkAuthorization`
    refuses one no configured implementation worker handles.
    """
    from tools import bootstrap

    return bootstrap.ROUTES["implementation"] if named is None else named


def _producers_of(configuration, *, worker_id=None):
    """The configured implementation workers' participants: who a first Work
    must be claimable by."""
    # THE EMITTED CONFIGURATION'S SHAPE: a configured worker's participant is
    # its `deployment`'s, which is what the serving composition reads.
    found = []
    for one in configuration.get("workers") or []:
        if worker_id is not None and one.get("worker_id") != worker_id:
            continue
        deployment = one.get("deployment") or {}
        role = one.get("role") or deployment.get("launch_role")
        participant = deployment.get("participant")
        if role == "implementation" and type(participant) is str:
            found.append(participant)
    return tuple(found)


DELEGATED_HELP = {
    "start-work": "Schedule a captured Job's first Run.",
    "reassign-worker": "Reassign a Job to an eligible configured worker.",
    "replace-run": "Request a replacement Run for a Job.",
    "withdraw-replacement": "Withdraw an unadmitted replacement request.",
    "take-manual-control": "Put an ordinary Job under owner phase control.",
    "open-host-run": "Open a MANUAL host Run for an existing Job; dispatches no worker.",
    "add-host-phase": "Declare a planned host phase on a MANUAL Run.",
    "start-host-phase": "Start a host phase on a MANUAL Run; reserves no allocation.",
    "note-host-phase": "Append an attributed note or finding to an open host phase.",
    "finish-host-phase": "Finish a host phase with outcome, evidence locators and a note.",
    "settle-attempt": "Settle an ended attempt through its original owners.",
    "start-phase": "Start an ordinary phase (--request-id) or a research-container phase.",
    "withdraw-start": "Withdraw an unadmitted owner Start.",
    "add-phase": "Add a phase to a manual research container.",
    "finish-phase": "Record a manual phase outcome.",
    "close-job": "Close a Job with the selected owner disposition.",
    "thread": "Read or post to the Job conversation, live or stopped.",
    "mark-done": "Record qualifying Job completion for prerequisites.",
    "recover-answered": "Recover the exact retained answered attempt.",
    "record-integration": "Record owner integration of reviewed bytes.",
    "decline-integration": "Record the owner decision not to integrate.",
    "archive-work": "Hide a closed Job and all its ended Runs.",
    "restore-work": "Restore visibility of an archived Job.",
    "archive-job": "Retired Run verb; use `job archive J` for Job visibility.",
    "restore-job": "Retired Run verb; use `job restore J` for Job visibility.",
    "drain-admissions": "Hold first dispatch of newly submitted Runs.",
    "resume-admissions": "Resume admissions for the selected drain epoch.",
    "drain-status": "Read the current admission drain.",
    "prepare-stop": "Prepare lossless execution stop.",
    "lossless-stop": "Stop execution with retained recovery evidence.",
    "resume-execution": "Resume execution after a lossless stop.",
    "close-worker": "Close a worker to new allocations.",
    "reopen-worker": "Reopen a worker for allocations.",
    "retire-worker": "Retire a closed worker after its allocations end.",
    "credential-recovery-withdraw": "Withdraw a failed credential initialization.",
    "credential-sweep": "Remove credential slots of attempts the store shows ended.",
    "review-uncertainty-items": "Read delivered review uncertainty decisions.",
    "settlement-preview": "Preview settlement evidence for a stopped attempt.",
    "settle-stopped": "Record settlement of a proved stopped attempt.",
    "settlement-status": "Read stopped-attempt settlement status.",
    "settlement-remove": "Remove a settled runtime through its owner.",
    "cancel-job": "Request cancellation of a Job.",
    "cancel-status": "Read Job cancellation progress.",
    "recovery-item": "Read the retained recovery decision item.",
    "recovery-decide": "Record the owner retained-recovery decision.",
    "publication-inspect": "Inspect held output publication.",
    "publication-decide": "Record the owner publication recovery decision.",
    "publication-status": "Read publication recovery status.",
}


def _store_options(parser):
    """The Job store triple every store-addressed verb takes."""
    parser.add_argument("--store", required=True,
                        help="the Job store's path; there is no default, and "
                             "one inside the checkout is what the external "
                             "state root exists to prevent")
    parser.add_argument("--incarnation", required=True,
                        help="this process's incarnation, which is what "
                             "restart recovery distinguishes managers by")
    # W83781: REQUIRED ON EVERY COMMAND, and deliberately not defaulted. Every
    # episode identity this store ever opens is derived in this Authority's
    # namespace; a default would be one operator's store deriving identities
    # in a namespace nobody chose, which is the collision this operand exists
    # to remove.
    parser.add_argument("--authority-uuid", required=True,
                        help="the 32-lowercase-hex Authority this Job store "
                             "belongs to; it namespaces every episode "
                             "identity the store derives, is persisted on "
                             "first open, and a later open naming another one "
                             "refuses without changing the store")


def _serve_options(serving):
    serving.add_argument("--control", required=True,
                         help="the Worker Manager control store; each act is "
                              "proved against this Job store's own intent, so "
                              "one already driving another Job store refuses "
                              "instead of being adopted")
    serving.add_argument("--operations", required=True,
                         help="module:attribute of the deployment factory "
                              "called with (job_store, control_store)")
    serving.add_argument("--interval", type=int, default=5,
                         help="seconds between ticks")
    serving.add_argument("--once", action="store_true",
                         help="recover and sweep exactly once, then stop")
    serving.add_argument("--engine", default="docker",
                         help="the OCI engine this deployment's expiry pass asks "
                              "to stop and inspect an overdue runtime")
    serving.add_argument("--custodian-image", default=None,
                         help="the custodian image digest the expiry pass normalizes "
                              "a reclaimed attempt's roots with; without it a "
                              "reclaimed resource is revoked and stopped but its "
                              "roots are not accounted for, so it stays held")


def serve_main(argv, *, clock=None, stream=None, prog="baton-v12-stack scheduler serve"):
    """`scheduler serve` (01L S6a; formerly `manager ... serve`): the persistent control loop."""
    parser = command_errors.ArgumentParser(prog=prog, description="Run the persistent scheduler control loop.")
    _store_options(parser)
    _serve_options(parser)
    taken = parser.parse_args(argv)
    return _serve(taken, clock or _utc_clock(), stream if stream is not None else sys.stdout)


def job_main(argv, *, clock=None, stream=None):
    """`job create --schedule` / `job submit` (01L S6b): the owning parser takes
    the Run store triple before its verb, so it is moved there."""
    verb, operands = argv[0], list(argv[1:])
    if verb == "create" and any(word == "--mode" or word.startswith("--mode=") for word in operands):
        return main(argv, clock=clock, stream=stream)
    front = []
    for flag in ("--store", "--incarnation", "--authority-uuid"):
        from tools import cli_renames
        value, operands = cli_renames._take(operands, flag)
        if value is not None:
            front += [flag, value]
    return main(front + [verb] + operands, clock=clock, stream=stream)


def main(argv, *, clock=None, stream=None):
    from tools import admission_control, cli_help, cli_renames
    # 01L S6a: a verb the rename table moved is refused naming its new spelling.
    said = cli_renames.refusal(["manager", *argv], moved_only=True) if argv else None
    if said is not None:
        raise command_errors.CommandRefusal(said)
    if argv and any(word in ("-h", "--help") for word in argv):
        if argv[0] == "start-phase":
            from tools import owner_phase_start, manual_job
            print(cli_help.form("Ordinary owner Start (selected by --request-id):", owner_phase_start.main, ["--help"]))
            print(cli_help.form("Research-container Start (without --request-id):", manual_job.main, ["start-phase", "--help"]))
            return 0
        if argv[0] == "create" and any(word == "--mode" or word.startswith("--mode=") for word in argv):
            return main(["create", "--help"], clock=clock, stream=stream)
    if argv and argv[0] in admission_control.COMMANDS:
        return admission_control.main(argv, clock=clock, stream=stream)
    import argparse
    # 03H: Job-level archive; the retired Run-level verbs refuse and name it.
    if argv and argv[0] in ("archive-work", "restore-work", "archive-job", "restore-job"):
        from tools import job_archive_command
        return job_archive_command.main(argv, clock=clock, stream=stream)
    if argv and argv[0] == "start-work":
        from tools import start_work
        return start_work.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "reassign-worker":
        from tools import worker_assignment
        return worker_assignment.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] in ("open-host-run", "add-host-phase", "start-host-phase", "note-host-phase", "finish-host-phase"):
        from tools import host_phase
        return host_phase.main(argv, clock=clock, stream=stream)
    if argv and argv[0] == "take-manual-control":
        from tools import manual_takeover
        return manual_takeover.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "settle-attempt":
        from tools import owner_settlement
        return owner_settlement.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "replace-run":
        from tools import replace_run
        return replace_run.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "withdraw-replacement":
        from tools import replacement_withdrawal
        return replacement_withdrawal.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "withdraw-start":
        from tools import start_withdrawal
        return start_withdrawal.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "start-phase" and any(word in ("--request-id", "--operation") or word.startswith(("--request-id=", "--operation=")) for word in argv):
        from tools import owner_phase_start
        return owner_phase_start.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] == "thread":
        from tools import job_thread
        return job_thread.main(argv[1:], clock=clock, stream=stream)
    from tools import (job_cancellation, publication_decision,
                       recovery_decision, stopped_settlement, review_uncertainty, credential_recovery, credential_sweep)
    if argv and argv[0] in ("design-proposal", "approve-design"):
        # 084E1: the design-only verbs are retired, not served internally: `run approval R` / `run approve R`
        # (`tools.design_approval_command`) serve every owner approval.
        raise command_errors.CommandRefusal(cli_renames.refusal(["manager", *argv]))
    if argv and argv[0] == "mark-done":
        from tools import prerequisite_command
        return prerequisite_command.main(argv, stream=stream)
    if argv and (argv[0] in ("add-phase", "start-phase", "finish-phase", "close-job")
                 or argv[0] == "create" and any(word == "--mode" or word.startswith("--mode=") for word in argv[1:])):
        from tools import manual_job
        return manual_job.main(argv, clock=clock, stream=stream)
    if argv and argv[0] == "recover-answered":
        from tools import recover_answered
        return recover_answered.main(argv[1:], clock=clock, stream=stream)
    if argv and argv[0] in ("record-integration", "decline-integration"):
        from tools import job_integration_command
        return job_integration_command.main(argv, clock=clock, stream=stream)
    if argv and argv[0] in credential_recovery.COMMANDS:
        return credential_recovery.main(argv, clock=clock, stream=stream)
    if argv and argv[0] in credential_sweep.COMMANDS:
        return credential_sweep.main(argv, clock=clock, stream=stream)
    if argv and argv[0] in review_uncertainty.COMMANDS:
        return review_uncertainty.main(argv, clock=clock, stream=stream)
    if argv and argv[0] in stopped_settlement.COMMANDS:
        return stopped_settlement.main(argv, clock=clock, stream=stream)
    if argv and argv[0] in job_cancellation.COMMANDS:
        return job_cancellation.main(argv, clock=clock, stream=stream)
    # W385624 / DESIGN REC-8: THE OWNER'S RETAINED-RECOVERY SURFACE, dispatched
    # here for the reason the two above are: each verb composes its own stores
    # and owners from the operands its act needs, and threading them through
    # this parser's shared operands would make one surface answer for four.
    if argv and argv[0] in recovery_decision.COMMANDS:
        return recovery_decision.main(argv, clock=clock, stream=stream)
    # W385695 / DESIGN REC-9: THE OWNER'S OUTPUT-PUBLICATION RECOVERY SURFACE,
    # dispatched here for the reason the three above are: each verb composes
    # its own stores and owners from the operands its act needs, and this
    # one's are different again -- it reaches the workspace owner for the
    # ORIGINAL bytes and the source-aware consumer for the candidate, neither
    # of which any other verb here asks anything of.
    if argv and argv[0] in publication_decision.COMMANDS:
        return publication_decision.main(argv, clock=clock, stream=stream)

    parser = command_errors.ArgumentParser(
        prog="job_manager",
        description="Submit Jobs, inspect status, or run the control loop.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Delegated commands (put the verb first, then --help):\n" + cli_help.listing(
            {**{verb: purpose for verb, purpose in DELEGATED_HELP.items() if verb not in cli_renames.moved("manager")},
             **cli_renames.moved_help("manager")}))
    _store_options(parser)
    # 01L S6b: `create`, `start-work` and `submit` are served publicly as
    # `job create --schedule`, `job schedule J` and `job submit`; this parser
    # keeps them (with their wire operands) for that composition only.
    commands = parser.add_subparsers(dest="command", required=True, metavar="{fresh-attempt,status}")

    submitting = commands.add_parser(
        "submit", help=argparse.SUPPRESS)
    submitting.add_argument("--document", required=True,
                            help="the submission JSON, or - for stdin")
    command_errors.request_id(submitting)
    submitting.add_argument("--project", help="explicit registered project UUID")
    submitting.add_argument("--source-commit", help="exact retained source commit")
    submitting.add_argument("--instance")
    submitting.add_argument("--authority")
    submitting.add_argument("--control")
    submitting.add_argument("--route")
    submitting.set_defaults(run=_submit)

    # W358969 / DESIGN REC-7: the supported retry, as one manager operation.
    retrying = commands.add_parser(
        "fresh-attempt",
        help="admit a fresh attempt at a Job whose execution failed")
    _fresh_attempt_options(retrying)
    retrying.set_defaults(run=_fresh_attempt)

    # W361912 / DESIGN SCH-1a: ORDINARY CREATION, AND NOTE WHAT IS ABSENT.
    # No --input-digest, no --policy-digest, no --profile, no --work-id and no
    # --document: every one of those is derived from the workers this instance
    # installed. An operand for any of them would be this command asking an
    # operator to configure the pool from a Job.
    creating = commands.add_parser(
        "create", aliases=["start-work"],
        help=argparse.SUPPRESS, description="Create one ordinary Job from a versioned template.")
    creating.add_argument("--source-commit", help="required exact Git commit for job schedule (no refs or defaults), "
                          "unless --source-base ready")
    creating.add_argument("--source-base", choices=["ready"], default=None,
                          help="job schedule only, instead of --source-commit: the first Run takes the project's "
                               "declared base (`instance repository update`) when the Job's prerequisites are met")
    creating.add_argument("--work", help="captured Job selected by job schedule")
    creating.add_argument("--instance", default=None,
                          help="the deployment's state root or its instance.json "
                               "(omitted, the command's own instance), whose installed "
                               "workers supply this Run's Job, input "
                               "digest, policy digest and runtime profiles, "
                               "and whose own bootstrap publishes its "
                               "binding")
    creating.add_argument("--control", default=None,
                          help="the Worker Manager control store, opened "
                               "READ-ONLY: a creation reads nothing of it "
                               "but the instance guard beside its workspace "
                               "root; omitted, the instance's own (059)")
    creating.add_argument("--authority", default=None,
                          help="the Authority store whose Job this Run runs "
                               "under; the deployment's derived Job is "
                               "reused when it is open and created once when "
                               "it does not exist; omitted, the instance's own")
    creating.add_argument("--task", required=True,
                          help="required nonblank display name; duplicate names are allowed")
    creating.add_argument("--design-profile", action="append", help="eligible installed designer profile; repeat for alternatives")
    creating.add_argument("--implementation-profile", action="append", help="eligible installed implementation profile; repeat for alternatives")
    creating.add_argument("--review-profile", action="append", help="eligible installed review profile; repeat for alternatives")
    creating.add_argument("--provider-diversity", choices=("preferred", "required"))
    creating.add_argument("--implementation-worker", help="bind this Job to this installed implementation worker ID")
    creating.add_argument("--statement", required=True,
                          help="the task as stated. Preserved in the "
                               "resolution and enforced by nothing; the "
                               "authoritative statement is the Job's own "
                               "dossier")
    creating.add_argument("--acceptance", required=True, action="append",
                          metavar="CRITERION",
                          help="one acceptance criterion, repeatable. At "
                               "least one is required: a Job with nothing to "
                               "be judged against cannot be independently "
                               "reviewed, which is this template's second "
                               "stage")
    creating.add_argument("--work-scope", required=True, action="append",
                          metavar="PATH",
                          help="one repository-relative path this task "
                               "covers, repeatable. This is the SELECTED "
                               "WORK scope a reviewer and an integrator read "
                               "a proposal against; it grants no "
                               "test-change authority")
    creating.add_argument("--test-scope", action="append", default=[],
                          metavar="PATH",
                          help="one repository-relative path this Job may "
                               "change tests at, repeatable and empty by "
                               "default. This is the bounded test-change "
                               "scope the submission carries as test_scope")
    creating.add_argument("--verification-profile-default", action="store_true", help="resolve the configured template/project verifier default")
    creating.add_argument("--verification-profile", default=None, help="installed provider-independent verifier name")
    creating.add_argument("--verification-profile-revision", type=int, default=None)
    creating.add_argument("--template", default=None,
                          help="the job template, e.g. implementation-review/4 "
                               "(or its exact version); required: `job create "
                               "--schedule` and `job schedule` name it and refuse "
                               "without it, naming the templates this pool's "
                               "workers serve (07U)")
    creating.add_argument("--project", help="explicit registered project UUID (required for new Jobs)")
    creating.add_argument("--source", default="installed",
                          help="which source this Job runs against. One "
                               "value is supported -- the one this instance "
                               "installed -- and it is an operand rather "
                               "than an assumption so a later source "
                               "selection has somewhere to go")
    creating.add_argument("--route", default=None,
                          help="the route a Job is created under, used only "
                               "when the deployment's derived Job does not "
                               "exist yet; omitted, the deployment's own "
                               "implementation route (the one its bootstrap "
                               "registers the implementation workers on), and "
                               "an explicit route no configured implementation "
                               "worker handles is refused before any Job or "
                               "Run is created")
    creating.add_argument("--wait-seconds", type=int,
                          default=REQUEST_WAIT_SECONDS,
                          help="when this instance's manager is serving, it "
                               "performs the creation: how long to wait for "
                               "its answer before reporting the request as "
                               "pending (exit %d). Repeating the command "
                               "reads the same request's status"
                               % PENDING_EXIT)
    creating.add_argument("--no-wait", action="store_true",
                          help="return as soon as the request is durably "
                               "recorded for the serving manager (exit 0, "
                               "state pending)")
    creating.add_argument("--request-file", help="retain original creation operands here before dispatch; reuse this file for exact retry")
    creating.add_argument("--job-id", default=None,
                          help="canonical UUIDv4; generated with OS randomness when omitted")
    creating.add_argument("--submission-id", default=None,
                          help="the submission identity; derived from the "
                               "Job id when omitted")
    creating.add_argument("--provider-turn-seconds", type=int, default=None,
                          help="this Job's provider-turn ceiling in seconds, "
                               "a permitted override; omitted takes the "
                               "instance default (`pool set-provider-turn`), "
                               "else preserves the runner default")
    creating.add_argument("--verification-command-seconds", type=int,
                          default=None,
                          help="this Job's verification-command ceiling in "
                               "seconds, a permitted override reaching all "
                               "three verification boundaries")
    creating.add_argument("--verification", action="append", default=None,
                          metavar="WORD",
                          help="one argument word of the command this Job is "
                               "verified by, repeatable in order (write a "
                               "word that starts with a dash as "
                               "--verification=-m); omitted, the deployment's "
                               "installed verification runs")
    creating.add_argument("--label", action="append", default=None,
                          metavar="LABEL",
                          help="one plain Job label, repeatable, applied "
                               "ONLY when this creation makes the Job "
                               "(W29401/W29400). A label is one opaque "
                               "lower-case value and never a name=value tag; "
                               "if the deployment's derived Job already "
                               "exists, a creation naming labels refuses by "
                               "name -- whether or not the Job carries them "
                               "-- rather than mutating or claiming it, and "
                               "reserves nothing; the one creation that "
                               "reuses it with labels is the creation that "
                               "minted it, run again with the Job still "
                               "carrying exactly what it minted (a refusal "
                               "past the reservation names the exact acts "
                               "that restore that, or requires a new Run "
                               "identity). Use `baton-v12-stack job "
                               "label J` for an existing Job, which is "
                               "an attributable authorized act of its own, "
                               "then create without --label")
    creating.add_argument("--control-profile", default=None,
                          help="the finite control profile this Job is "
                               "admitted under (LIM-5), for example "
                               "documentation/1: persisted correction-round "
                               "allowance and stage/Job wall deadlines, "
                               "enforced by the serving manager; omitted "
                               "admits the Job under no finite control")
    creating.set_defaults(run=_create)

    reading = commands.add_parser(
        "status", help="print the read-only status projection")
    reading.add_argument("--control", default=None,
                         help="the Worker Manager control store; without it "
                              "the projection reports canonical=false rather "
                              "than an empty pipeline, and with one that is "
                              "driving another Job store it refuses rather "
                              "than projecting that store's offers as these "
                              "Jobs'")
    reading.add_argument("--observe", default=None,
                         help="an observation-only deployment factory as "
                              "module:attribute, which reconstructs this "
                              "attempt's durable launch and exchange files so "
                              "the projection can report a worker's terminal; "
                              "without it the exchange is reported as null, "
                              "which is 'nobody looked' rather than 'nothing "
                              "happened'. It opens no Authority and carries "
                              "no act, and it does not refresh the runtime "
                              "axis -- that is the serving loop's, because "
                              "reconciling records what it saw")
    from baton_v12.job_manager import project_views
    project_views.arguments(reading)
    reading.add_argument("--authority-store", help="read-only project catalog, including empty projects")
    reading.add_argument("--deployment", help="the deployment's stage-execution configuration (BATON_V12_STAGE_EXECUTION_CONFIG): "
                                              "the read is direct status's, its instance's mail included")
    reading.add_argument("--serve-reads", action="store_true",
                         help="04B: stay up and answer `read <path>` requests on stdin, one compact "
                              "document per request, keeping version-proven memos between reads "
                              "(the publisher's warm reader)")
    reading.set_defaults(run=_status)


    from tools.creation_ports import ImplementationWorkerRequired

    if argv and any(word in ("-h", "--help") for word in argv):
        from tools import manual_job
        creating.epilog = cli_help.form("Manual research-container create (selected by --mode manual):", manual_job.main, ["create", "--help"])
    cli_help.inherited_options(parser)
    taken = parser.parse_args(argv)
    try:
        return taken.run(taken, clock or _utc_clock(), stream if stream is not None else sys.stdout)
    except ImplementationWorkerRequired as refusal:
        command_errors.diagnostic(f"refused: {refusal}", file=sys.stderr)
        return 1


def _module_again(argv):
    """07U: this module run as a program, again with `added` words (`SCHEDULING_COMMAND`)."""
    def again(added):
        return [sys.executable, "-m", "tools.job_manager", *argv, *added], [one for one in added if one[:1] + one[-1:] == "<>"]
    return again


if __name__ == "__main__":
    SCHEDULING_COMMAND.set(("python3 -m tools.job_manager", _module_again(sys.argv[1:])))
    raise SystemExit(command_errors.run(main, sys.argv[1:]))
