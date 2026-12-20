"""The three owners a fresh attempt composes, each behind its own API. W358969.

DESIGN REC-7 says the manager composes "Work authorization and host
runtime/resource exclusion through their owning APIs" and that "script-side
prechecks cannot substitute for manager enforcement". Both halves of that
sentence shape this file.

EVERY OBJECT HERE REPORTS A FACT AND PERFORMS AT MOST ONE NAMED EFFECT.
Not one of them decides whether a runtime has ceased, whether a Work may be
reused, or whether a binding is good enough -- those are rules, the rules are
`job_manager.fresh_attempt`'s, and an adapter holding one would be the pilot's
helper again under a new name. What they do is reach the right owner: the
Worker Manager's attempt and token records, the Authority's Work projection,
and the deployment configuration's own preparation and selector.

AND NOT ONE OF THEM OPENS A STORE IT WAS NOT HANDED, reads a database file
directly, or copies one. The review that preceded this Work refused a helper
for doing exactly that; the answer is not a better copy, it is asking the
owner.
"""

import errno
import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.contracts.errors import name_value
from baton_v12.worker_manager import attempts


def instance_identity(root):
    """What this instance IS, from its own layout and its own documents.

    W359719 review R14. The CLI passed the control store operand to the host
    port as the path that operand was supposed to be checked against, which
    compares a name with itself and establishes nothing -- a probe composed
    the real ports over an unrelated EMPTY control store and the admission
    read its absences as this instance's own history.

    SO THE FACTS COME FROM THE INSTANCE, NOT FROM THE CALLER. `bootstrap`
    derives where this root's four stores live, and the emitted configuration
    names the Authority this deployment belongs to. Everything a caller
    supplies is then compared against these; a caller naming a path twice is
    not evidence, and this is what it is evidence against.
    """
    from tools import bootstrap

    places = bootstrap.layout(root)
    place = Path(places["configuration"])
    if not place.exists():
        raise BindingRefusal(
            f"{place} does not exist; an instance that has emitted no "
            f"deployment configuration cannot say which stores and which "
            f"Authority it owns")
    configuration = json.loads(place.read_text())
    return {"root": os.path.realpath(str(root)),
            "job_store": os.path.realpath(places["job_store"]),
            "control_store": os.path.realpath(places["control_store"]),
            "authority_store": os.path.realpath(places["authority_store"]),
            "authority_uuid": configuration.get("authority_uuid")}


def _required(identity, what):
    """Every owner port says which instance it answers for. W359719 R17."""
    if identity is None:
        raise ContractRefusal(
            "refused", "precondition",
            f"{what} was composed without an instance identity; a fresh "
            f"attempt trusts what its owners report about one deployment, "
            f"and a port that cannot name the deployment it answers for "
            f"cannot be checked against the others")
    return identity


def _agreeing(named, supplied, what, identity):
    if os.path.realpath(str(supplied)) != identity[named]:
        raise ContractRefusal(
            "refused", "precondition",
            f"the {what} this command was given is {str(supplied)!r} and "
            f"instance {identity['root']!r} owns {identity[named]!r}; a "
            f"fresh attempt is admitted against the instance whose failure "
            f"it repeats, and a store that belongs to another deployment "
            f"answers for another deployment")
    return identity[named]


class BindingRefusal(Exception):
    """An operator-facing refusal from the deployment configuration's owner.

    NAMED RATHER THAN `FileNotFoundError`, because every one of these is a
    statement about this instance rather than about a missing file: the thing
    it says is what the operator has to fix.
    """


class InstanceOwnership:
    """Become the one manager acting on this instance, or refuse. W358969 R7.

    THIS IS THE PRODUCT'S OWN EXCLUSION, not a new one.
    `workspaces.hold_manager_instance` is described by its own docstring as
    the guard taken "before a manager dispatches work or mutates a managed
    resource", and `single_worker` takes it for exactly the second reason --
    writing a configuration into a manager's store. A fresh attempt mutates
    the deployment configuration and reads the host's record of a failed
    execution, so it is the same act and it takes the same guard.

    WHAT IT ACTUALLY BUYS, stated precisely. A serving manager holding this
    instance makes this admission REFUSE instead of racing it. Two admissions
    in two processes cannot both act on one instance's configuration. And the
    host evidence is read while the guard is held, which is the difference
    between a coherent observation and an exclusion: the one writer that
    could change those answers is the manager whose guard this now holds.

    WHAT IT DOES NOT BUY, equally precisely. It is not cessation evidence. A
    guard nobody holds means no manager is running HERE; it says nothing
    about a container that is still alive, which is why the runtime and token
    axes are still read and still fail closed on unknown.
    """

    def instance(self):
        return self._identity

    def __init__(self, control, workspace_storage, root=None,
                 identity=None):
        # NOT REQUIRED HERE AND SAID OUT LOUD: this port is also constructed
        # by the cases that drive the guard itself, where there is no
        # admission and no instance to answer for. The MANAGER requires an
        # identity from every port it is handed, which is where the rule
        # belongs; this constructor is reachable from the guard proofs too.
        self._control = control
        self._place = workspace_storage
        # WHERE THE INVOCATION LOCKS LIVE. The workspace root is this
        # instance's own mutable state and is already the thing the guard
        # names, so an admission's lock sits beside it rather than in a
        # directory chosen here.
        self._root = Path(root if root is not None else workspace_storage)
        self._root.mkdir(parents=True, exist_ok=True)
        self._identity = identity

    @contextmanager
    def held(self):
        """Hold this instance for the life of THIS admission, among any number.

        Review R13: the first cut asked whether the guard existed, acquired,
        and released unless it had been borrowed. Two overlapping admissions
        both saw it unheld, both got the same cached descriptor, and the
        first one to finish closed it while the second was still running.
        A check before an acquisition is not an acquisition.

        `workspaces.borrow_manager_instance` is the owning module's own
        counted hold: the last borrower out releases, and only if this chain
        of borrows acquired the guard rather than finding a serving owner
        already holding it. The count lives beside `_HELD_GUARDS` and is
        cleared by the same fork handler, so the process-global cache and the
        fork rule are exactly as they were.
        """
        from baton_v12.worker_manager import workspaces

        with workspaces.borrow_manager_instance(self._control,
                                                self._place) as guard:
            yield guard

    @contextmanager
    def invocation(self, job_id):
        """EXCLUSIVE OWNERSHIP OF ONE ADMISSION'S EXECUTION. Review R8.

        A HOLDER IS A NAME AND THIS IS A LOCK, which is the distinction the
        candidate was missing. `fresh_attempts.holder` says which manager may
        RESUME an interrupted admission; it is a stable identity, so two
        concurrent calls under one incarnation both satisfied it and both ran
        the external effects. The instance guard did not close that gap
        either: its documented cache answers the guard this process already
        holds.

        `flock` ON THIS ADMISSION'S OWN FILE answers both halves at once. Two
        descriptors contend whether they are in two processes or two threads
        of one, so a concurrent invocation is refused rather than admitted --
        and the kernel drops the lock when a holder dies, so an INTERRUPTED
        admission leaves nothing to clear and the same request simply resumes.
        A lease with a clock would have had to guess when an unseen manager
        stopped, which is the inferred cessation this operation refuses.

        NON-BLOCKING, because a command that queued behind another admission
        would look like a slow one.
        """
        place = self._root / f".fresh-attempt.{_safe(job_id)}.invocation"
        descriptor = os.open(str(place),
                             os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as fault:
                if fault.errno not in (errno.EACCES, errno.EAGAIN,
                                       errno.EWOULDBLOCK):
                    raise
                raise ContractRefusal(
                    "refused", "precondition",
                    f"another admission of {job_id!r} is in flight on this "
                    f"host and owns its Work authorization, binding and "
                    f"submission; one of them performs those effects. Let it "
                    f"finish and run the same request again, which replays a "
                    f"completed admission and resumes an interrupted one"
                ) from None
            yield
        finally:
            os.close(descriptor)

    @classmethod
    def of(cls, control, configuration, identity=None):
        """The workspace root this instance's own configuration names."""
        places = {one["deployment"].get("workspace_storage")
                  for one in configuration.get("workers") or []}
        places.discard(None)
        if len(places) != 1:
            raise BindingRefusal(
                f"this deployment's workers name {sorted(places)!r} as their "
                f"workspace storage and one instance is guarded as one root; "
                f"nothing was changed")
        return cls(control, sorted(places)[0], identity=identity)


def _safe(job_id):
    """A Job id as ONE path component, with nothing that could escape it."""
    return "".join(one if one.isalnum() or one in "-_." else "_"
                   for one in job_id)[:128] or "unnamed"


class HostExclusion:
    """What the Worker Manager records about each prior attempt.

    THE STORE MUST BE THIS INSTANCE'S. Review R11: absence in an arbitrarily
    supplied control store says nothing about this Job, so the handle is held
    to the path this instance's own configuration names before anything is
    read out of it, and the answer carries the host that gave it.

    ONE COMPOSED READ PER ATTEMPT, taken from `runtime_recovery_inventory`
    rather than assembled here: that reader already pairs an attempt's runtime
    axes with its workspace token, and it says in its own words that an absent
    token is "explicit uncertainty, never a synthetic non-launch proof". A
    second pairing in this file would be a second chance to get that wrong.

    ABSENCE IS REPORTED AS ABSENCE. An attempt identity the manager derived
    and this host never recorded anything under answers `None`, and what that
    means is the caller's to decide.
    """

    def __init__(self, control, identity):
        self._control = control
        # WHICH HOST THIS IS SUPPOSED TO BE, from the INSTANCE's own layout.
        # Review R11 asked for the check and review R14 found that the first
        # cut performed it against the caller's own operand. The expected
        # path is now `instance_identity`'s, which `bootstrap.layout` derives
        # from the instance root -- a fact about the deployment rather than
        # an echo of the command line.
        # REQUIRED, NOT OPTIONAL. Review R17: a real host port built with no
        # identity defaulted to unbound, the manager skipped it, and an
        # admission read an unrelated EMPTY control store as this instance's
        # own history. An owner port that cannot say which deployment it
        # answers for is not one this operation can trust, and a test double
        # declares a synthetic instance exactly as a real port declares a
        # real one rather than being excused the question.
        self._identity = _required(identity, "a host exclusion port")
        self._expected = self._identity["control_store"]
        # AND THE STORE IT WRAPS IS PROVED AT BIRTH, not at the first read:
        # a port that could be constructed over another deployment's store
        # and only refuse later is one a caller can hold while believing it
        # is bound.
        here = getattr(control, "database", None)
        if os.path.realpath(str(here or "")) != self._expected:
            raise ContractRefusal(
                "refused", "precondition",
                f"this host's control store is {here!r} and instance "
                f"{self._identity['root']!r} owns {self._expected!r}; "
                f"evidence about a failed execution read from another "
                f"deployment's store is evidence about another deployment")

    def instance(self):
        """Which instance this port answers for, or `None` if unbound."""
        return self._identity

    def evidence_of(self, attempt_ids):
        # ONE COHERENT BOUNDARY, which is the strongest thing a read-only
        # consumer can take. `runtime_recovery_inventory` says its caller must
        # "exclude concurrent writers before using this inventory", and a
        # read-only handle HAS no exclusion to offer -- the serving loop is
        # the writer and nothing supported reserves it. `ControlStore.snapshot`
        # at least makes every attempt in this answer describe ONE state of
        # that store rather than several, so a torn read cannot produce an
        # attempt set that never existed. THE RESIDUAL IS NAMED RATHER THAN
        # PAPERED OVER: see `UNRESERVED_EXCLUSION`.
        here = getattr(self._control, "database", None)
        if self._expected is not None \
                and os.path.realpath(str(here or "")) \
                != os.path.realpath(str(self._expected)):
            raise ContractRefusal(
                "refused", "precondition",
                f"this host's control store is {here!r} and instance "
                f"{self._identity['root']!r} owns {self._expected!r}; "
                f"evidence about a failed execution read from another "
                f"deployment's store is evidence about another deployment")
        wanted = set(attempt_ids)
        held = {}
        with self._control.snapshot() as control:
            for entry in attempts.runtime_recovery_inventory(control):
                if entry["attempt_id"] in wanted:
                    held[entry["attempt_id"]] = {"runtime": entry["runtime"],
                                                 "token": entry["token"]}
        # EVERY REQUESTED IDENTITY GETS A KEY, so "this host holds nothing for
        # it" and "nobody asked about it" cannot be confused by the caller --
        # and the caller's fail-closed rule depends on telling them apart.
        answer = {attempt_id: held.get(attempt_id)
                   for attempt_id in attempt_ids}
        # AND WHICH HOST ANSWERED, so an absence is attributable to a named
        # store rather than to "somewhere".
        answer["host"] = here
        return answer


# The contract a deployment's Works are created under; `bootstrap` names the
# same one for the Works its bound Jobs bring.
ASSIGNMENT_CONTRACT = "v12-assignment-1"


class WorkAuthorization:
    """The Authority's own answer about one Work, and its own creation act.

    ABSENCE IS CONFIRMED BY A SECOND OWNER READ rather than by reading a
    refusal's prose. `project_work` refuses an unknown Work, and branching on
    the wording of that refusal would be a branch that changes when the
    sentence is improved -- so an unknown Work is one whose CREATION RECORD is
    also absent, which is a fact rather than a message.
    """

    def __init__(self, authority, *, route, identity, producers=()):
        self._authority = authority
        self._route = route
        # W321608 (native-labels-3): THE CONFIGURED IMPLEMENTATION WORKERS a
        # first Work must be claimable by. `create_work` refuses a route none
        # of them handles rather than creating a Work no configured worker
        # could ever claim -- which is what a hard-coded default once did.
        self._producers = tuple(producers)
        self._identity = _required(identity, "a Work authorization port")
        # THE AUTHORITY IT WRAPS IS THIS INSTANCE'S. An Authority handle is
        # the one capability here that can mint a Work, so which one it is
        # is proved rather than assumed from the path a caller named.
        held = authority.authority_uuid
        if self._identity.get("authority_uuid") not in (None, held):
            raise ContractRefusal(
                "refused", "precondition",
                f"this Authority is {name_value(held)} and instance "
                f"{self._identity['root']!r} is configured for "
                f"{name_value(self._identity.get('authority_uuid'))}; a "
                f"Work created or read on another Authority is another "
                f"deployment's Work")

    def instance(self):
        return self._identity

    def existing_admission_permit(self, job_id):
        return next((row for row in self._authority.admission_permits(self._identity["root"]) if row["job_id"] == job_id), None)

    def recovery_association(self, *, project_uuid, source_commit):
        from tools.creation_ports import ProjectAdmission
        port = ProjectAdmission(self._identity["root"], self, {}, {"project_uuid": project_uuid})
        port.validate(project_uuid)
        selected = port.nomination_source(source_commit)
        return dict(selected, authority_uuid=self._authority.authority_uuid, instance_id=self._identity["root"])

    def work_project(self, work_id):
        return self._authority.work_project(work_id)

    def admission_permit(self, **operands):
        from baton_v12.authority import drain
        from baton_v12.job_manager import fresh_attempt
        if operands["operation_id"] == "admission:" + fresh_attempt.admit_operation_id(operands["job_id"]):
            if self.existing_admission_permit(operands["job_id"]) is None and self.work_of(operands["work_id"]) is None:
                self._validate_creation_route()
            operands["work_creation"] = dict(route=(operands.get("association") or {}).get("work_route", self._route), contract=ASSIGNMENT_CONTRACT,
                operation_id=fresh_attempt.work_operation_id(operands["job_id"]))
        from tools import instance, project_catalog
        path = instance.layout(self._identity["root"])["instance"]
        selector = instance.read(path)
        instance.verify(selector)
        owner = project_catalog._authenticate(selector, path)
        with Authority.open(self._identity["authority_store"], expected_authority_uuid=self._authority.authority_uuid) as authority:
            return drain.recovery_permit(authority._core, owner=owner, instance_id=self._identity["root"], **operands)

    def work_of(self, work_id):
        try:
            return self._authority.project_work(work_id)
        except Refusal:
            if self._authority.work_creation(work_id) is None:
                return None
            raise

    def minted_by(self, work_id):
        """The Authority's own record of the act that made this Work, or None.

        W385292: a creation that reuses an existing Work with labels has to
        PROVE it is the creation that minted it, and the proof is read from
        the Authority's creation record -- the operation identity the minting
        act was performed under -- rather than inferred from a label set that
        any authorized act could have produced on anybody's Work.
        """
        return self._authority.work_creation(work_id)

    def create_work(self, work_id, *, operation_id, labels=()):
        """W29401: and the create-time Work labels the caller asked for.

        DEFAULTED TO NONE, so every existing caller -- `fresh_attempt`'s own
        authorization among them -- creates exactly the Work it created
        before. The labels travel to `Authority.create_work`, which validates
        the grammar, enforces the cardinality against what the Work would then
        hold and writes the row and its label events in ONE transaction at one
        instant. Nothing is normalized, deduplicated or bounded here: a second
        opinion about a label is a second grammar.
        """
        self._validate_creation_route()
        # UNDER THE V12 ASSIGNMENT CONTRACT, as `bootstrap` creates a bound
        # Job's Work (W321608): a Work created without it answers its claim
        # with no assignment generation, and the serving composition refuses
        # that answer -- "the claim answer's generation is a whole assignment
        # generation ... this is none" -- so the first Job never dispatches.
        self._authority.create_work(work_id, self._route,
                                    operation_id=operation_id,
                                    contract=ASSIGNMENT_CONTRACT,
                                    labels=tuple(labels))
        return self._authority.project_work(work_id)

    def _validate_creation_route(self):
        if self._producers and not any(
                self._authority.handles_route(self._route, one)
                for one in self._producers):
            raise ContractRefusal(
                "refused", "precondition",
                f"route {name_value(self._route)} resolves to none of this "
                f"deployment's configured implementation workers "
                f"({', '.join(self._producers)}); a Work created there could "
                f"never be claimed, so no Work and no Job was created. The "
                f"deployment registers its implementation workers on the "
                f"route its bootstrap names; omit --route to create there")

    def dispose(self):
        """Give back the Authority handle `opened` took. W386365."""
        self._authority.dispose()

    @classmethod
    def opened(cls, path, *, authority_uuid, route, identity, producers=()):
        return cls(Authority.open(path,
                                  expected_authority_uuid=authority_uuid),
                   route=route, identity=identity, producers=producers)


class DeploymentBinding:
    """The deployment configuration: what it binds, and what can serve it.

    THE OWNER OF THIS DOCUMENT IS `bootstrap`, so an additive binding is
    prepared by `bootstrap.prepare` over this instance's own install document
    rather than by editing `deployment.json` in place. That call revalidates
    the WHOLE deployment through `stage_execution.held_configuration` and
    refuses to change anything a repeated bootstrap must preserve -- which is
    why adding a Job this way cannot quietly move an existing Job's Work, base
    or target.

    AND THE SECOND QUESTION IS ASKED OF THE SELECTOR, not of the document.
    `stage_execution.servable_workers` is the scheduler's own rule; a
    comparison written here would be a copy of it, and the pilot proved what
    that copy costs -- a configuration that validated cleanly and whose stages
    no worker could ever be selected for.
    """

    def __init__(self, root, *, stream=None, identity=None):
        self._root = Path(root)
        self._stream = stream
        self._identity = identity

    def instance(self):
        return self._identity

    # -- the two documents, read as ordinary files -------------------------

    def configuration(self):
        """This instance's emitted configuration, for a caller that needs it.

        The command composes the ownership port from the same document this
        adapter binds into, and reading it twice from two places would be two
        accounts of one instance.
        """
        return self._configuration()

    def _configuration(self):
        from tools import bootstrap

        place = Path(bootstrap.layout(self._root)["configuration"])
        if not place.exists():
            raise BindingRefusal(
                f"{place} does not exist; this instance has no emitted "
                f"deployment configuration to bind a fresh attempt into")
        return json.loads(place.read_text())

    def _install(self):
        """The input document `prepare` consumes, as this instance kept it.

        `bootstrap.install` writes it beside the configuration precisely so a
        later in-place preparation does not have to be handed a document
        somebody reconstructed.
        """
        place = self._root / "install-inputs.json"
        if not place.exists():
            raise BindingRefusal(
                f"{place} does not exist; an additive binding is prepared "
                f"from this instance's own install document and there is "
                f"nothing here to add to")
        return json.loads(place.read_text())

    # -- the port ----------------------------------------------------------

    def binding_of(self, job_id):
        for one in self._configuration().get("job_bindings") or []:
            if one.get("job_id") in (job_id, None):
                return one
        return None

    def bind(self, job_id, *, like, work_id):
        """Add one Job binding, derived from the one being replaced.

        THE INPUT CONTRACT IS `bootstrap._JOB`, which names `work_id` ONCE.
        The first cut of this adapter wrote `job_work_id` -- the EMITTED
        binding's spelling -- and `prepare` refused every call with "nothing
        reads jobs[1].job_work_id". The two documents are not the same
        document: `deployment.json` is what `stage_execution` consumes and
        `install-inputs.json` is what `bootstrap` consumes, and this is the
        second one.

        DERIVED RATHER THAN COMPOSED FROM OPERANDS. The source worker, the
        declared base and the canonical target are this deployment's facts
        about the specification being re-attempted; a fresh attempt that chose
        its own would be a different Job wearing the same task.
        """
        with self._publishing():
            return self._bind(job_id, like=like, work_id=work_id)

    def bind_recovery(self, job_id, *, like, work_id, project_source):
        """Carry the successor's journalled association into its inert binding."""
        with self._publishing():
            return self._bind(job_id, like=like, work_id=work_id, project_source=project_source)

    @contextmanager
    def _publishing(self, *, image_upgrade=False, policy_transition=False, runtime_upgrade=False):
        """ONE WRITER AT A TIME over this instance's configuration.

        Review R5: the first cut read, modified and prepared with nothing in
        between, through one fixed `.tmp` path -- so two admissions could
        interleave and the second could publish a document composed before
        the first one's Job existed. The instance guard excludes another
        PROCESS; this excludes another caller inside one, and both of them
        together are what make the publication effectively once.

        `flock` ON ITS OWN DESCRIPTOR, which two opens in one process contend
        for exactly as two processes do, and which the kernel releases if
        this process dies holding it.
        """
        place = self._root / ".fresh-attempt.publication"
        descriptor = os.open(str(place),
                             os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            for skipped, kind in ((runtime_upgrade, "runtime"), (policy_transition, "policy"), (image_upgrade, "image")):
                if not skipped and (self._root / _PENDING[kind][0]).exists():
                    raise pending_refusal(self._root, kind)
            yield
        finally:
            os.close(descriptor)

    def _bind(self, job_id, *, like, work_id, project_source=None):
        import sys

        from tools import bootstrap

        # RE-READ INSIDE THE LOCK, because everything this composes from may
        # have been published by the caller that just released it.
        if self.binding_of(job_id) is not None:
            return self.binding_of(job_id)
        document, jobs, prior = self._reconciled(like)
        if any(one.get("job_id") == job_id for one in jobs):
            # ALREADY IN THE INPUT DOCUMENT AND NOT IN THE CONFIGURATION: an
            # interrupted publication, repaired by preparing the document it
            # already describes rather than by appending a second entry.
            fresh = [one for one in jobs if one.get("job_id") == job_id][0]
            if fresh.get("work_id") != work_id:
                raise BindingRefusal(
                    f"this instance's install document already names Job "
                    f"{job_id!r} on Work {fresh.get('work_id')!r} and this "
                    f"fresh attempt runs under {work_id!r}; nothing was "
                    f"changed")
            if project_source is not None and fresh.get("project_source") != project_source:
                raise BindingRefusal("retained recovery binding has a different project source")
            document = dict(document, jobs=jobs)
        else:
            fresh = dict(prior, job_id=job_id, work_id=work_id)
            # A linked continuation reuses the Work, not the original Job's
            # nomination receipt. Keep that receipt only on its original binding.
            fresh.pop("work_selection", None)
            if project_source is not None:
                fresh["project_source"] = project_source
            document = dict(document, jobs=jobs + [fresh])
        # THE INPUT FILE IS WRITTEN FIRST, and that ordering is the recovery
        # story. `prepare` publishes the configuration; if this process dies
        # between the two, an input document that was written AFTERWARDS would
        # be missing a Job the configuration binds -- and `conflicts` refuses
        # exactly that, so the NEXT retry could never be prepared at all. An
        # input naming a Job the configuration does not yet bind is the
        # harmless direction: `prepare` is what makes it real, and running it
        # again finishes the job.
        self._publish_install(document)
        bootstrap.prepare(document,
                          stream=self._stream if self._stream is not None
                          else sys.stdout)
        return self.binding_of(job_id)

    def _reconciled(self, like):
        """The install document, PROVED against what this instance now binds.

        AN INITIAL INSTALL INPUT IS NOT THE CURRENT CONFIGURATION, and
        assuming it is would silently prepare a document that DROPS a Job --
        which `bootstrap.conflicts` refuses, late and with a sentence about a
        Job that "stops being named" rather than about the stale file that
        caused it. So the disagreement is found here, named here, and refused
        here.
        """
        document = self._install()
        jobs = [dict(one) for one in self._install_jobs(document)]
        named = {one.get("job_id") for one in jobs}
        bound = {one.get("job_id") for one in
                 (self._configuration().get("job_bindings") or [])}
        missing = sorted(one for one in bound - named if one is not None)
        if missing:
            raise BindingRefusal(
                f"this instance binds {', '.join(repr(one) for one in missing)}"
                f" and its install document does not name "
                f"{'them' if len(missing) > 1 else 'it'}; preparing from that "
                f"document would drop a configured Job, so nothing was "
                f"changed. Reconcile install-inputs.json with deployment.json "
                f"before a fresh attempt is admitted here")
        prior = None
        for one in jobs:
            if one.get("job_id") == like:
                prior = one
        if prior is None:
            raise BindingRefusal(
                f"this instance's install document names no Job {like!r}, so "
                f"there is nothing for a fresh attempt to be derived from")
        return document, jobs, prior

    def declare_base(self, commit, before=lambda: None):
        """07S (owner ruling 2026-12-19): the instance's own declared base becomes `commit`.

        The instance's base lives in ONE place, its install document's `line_declared_base` and
        `canonical_target_id` (`bootstrap.INSTANCE_SOURCE`, set together, as `bootstrap.declared_base`
        derives them at install); the emitted `/2` configuration carries bases only inside Job
        bindings, so a serving manager's configuration is unchanged and no stop is needed. Under the
        one writer lock, so a creation binding a Job meanwhile reads the old base or the new one,
        never half of each. `before` (the caller's effects) runs inside the lock, after every refusal
        this can give. Bound Jobs keep their own bases. True when the document changed."""
        with self._publishing():
            document = self._install()
            declared = dict(document, line_declared_base=commit, canonical_target_id=commit)
            before()
            if declared == document:
                return False
            self._publish_install(declared)
            return True

    def _publish_install(self, document):
        """Keep the input document and the emitted configuration in step.

        A later fresh attempt derives from this file, so an instance whose
        configuration binds three Jobs and whose install document names two
        would prepare a document that DROPS one -- and `bootstrap.conflicts`
        refuses exactly that, which would make the second retry impossible
        for a reason the operator could not see.

        WRITTEN ATOMICALLY, by rename, so an interrupted write cannot leave
        the document this adapter derives from as partial JSON.
        """
        place = self._root / "install-inputs.json"
        # A NAME THIS WRITER OWNS. One fixed `.tmp` path is a file two
        # concurrent writers would each believe was theirs; the rename onto
        # the real name is still atomic either way, but what gets renamed
        # would be whichever one finished writing last.
        temporary = Path(f"{place}.{os.getpid()}.{id(document):x}.tmp")
        try:
            temporary.write_text(json.dumps(document, indent=2,
                                            sort_keys=True) + "\n")
            # 07S round 4: THE MODE IS SET BEFORE THE RENAME, from the file it replaces (or the owner file
            # mode), never the caller's umask -- a group-writable result is refused by every owner command.
            from tools import bootstrap
            bootstrap.owner_file(str(temporary), like=str(place))
            temporary.replace(place)
        finally:
            if temporary.exists():
                temporary.unlink()

    @staticmethod
    def _install_jobs(document):
        from tools import bootstrap

        return bootstrap.jobs_of(document)

    def publication_worker(self):
        """THE INSTALLED DETERMINISTIC PUBLICATION WORKER, or `None`.

        W385695 / DESIGN REC-9 checkpoint 2. A publication recovery is served
        by a separately selected no-provider worker in the publication lane,
        and WHICH worker that is is deployment configuration -- so the
        question is asked of this port and answered from the instance's own
        emitted document, exactly as every other binding question is.

        `None` IS THE HONEST ANSWER FOR EVERY INSTANCE THAT HAS NOT INSTALLED
        ONE: the reusable worker is installed once -- composed by
        `pool compose-worker --role publication` and named in the install
        document -- and not per recovery. The admission boundary
        turns that `None` into a HELD prerequisite naming this owner, which is
        exactly what must happen -- rather than routing a publication stage to
        the workers that run implementations.

        A CONFIGURED WORKER IS RECOGNISED EXPLICITLY AND NOTHING IS INFERRED.
        The role word must be the publication lane's own; a worker in another
        lane, or one eligible for another stage kind, is not answered here
        even if it is the only worker this deployment has.
        """
        from baton_v12.job_manager import scheduler

        for one in self._configuration().get("workers") or []:
            if one.get("role") != scheduler.PUBLICATION_LANE:
                continue
            deployment = one.get("deployment") or {}
            manifest = deployment.get("input_manifest") or {}
            # W385695 checkpoint 2: THE JOB-SCOPED IDENTITY, NOT THE WHOLE
            # RUNTIME MANIFEST DIGEST. The first cut answered
            # `manifest_digest` here, and a recovery Job submitted under it
            # could never be served: the worker lifecycle's own `_matches`
            # holds a Job to `job_input_identity(manifest)` -- the projection
            # that leaves each worker free to select its own image -- and
            # refuses the whole digest as a legacy identity. That defect was
            # invisible while the publication was a host copy that never went
            # through the worker lifecycle at all.
            from baton_v12.contracts.manifest import job_input_identity
            try:
                identity = job_input_identity(
                    manifest, what="the installed publication worker's "
                                   "configured input")
            except ContractRefusal:
                identity = None
            return {"worker_id": one.get("worker_id"),
                    "participant": deployment.get("participant"),
                    "lane": scheduler.PUBLICATION_LANE,
                    "profile_name": deployment.get("profile_name"),
                    "profile_digest": deployment.get("profile_digest"),
                    "eligible_kinds": [scheduler.PUBLICATION_LANE],
                    # THE IDENTITY A RECOVERY JOB IS SUBMITTED UNDER: this
                    # worker's manifest, projected to its Job-scoped members.
                    # A Job submitted under anything else is a Job this worker
                    # could never be offered.
                    "input_digest": identity}
        return None

    def publication_input(self, job_id, *, work_id, task=None):
        """THE INPUT IDENTITY ONE RECOVERY IS SUBMITTED UNDER, or `None`.

        W385695 (review 2026-11-23T18-55-03Z R3). `publication_worker` above
        answers what is INSTALLED, and an installed worker's manifest names
        the Work it was installed against. A recovery runs on the ORIGINAL
        Job's Work under the original Job's task, so the identity its Job
        carries is the installed declarations bound to those two -- and that
        binding is `stage_execution`'s own derivation, the one `serving`
        compares and the serving composition delivers. Asked here rather than
        composed, for `serving`'s reason: a second derivation in this adapter
        would be a copy of the selector's, and the pilot proved what a copy
        costs.

        NOTHING IS WRITTEN AND NOTHING INSTALLED IS CHANGED. The answer is a
        digest of a document derived in memory from the emitted
        configuration; the configuration file is read and left alone.
        """
        from tools import stage_execution

        return stage_execution.publication_input_identity(
            self._configuration(),
            {"job_id": job_id, "job_work_id": work_id}, task)

    def serving(self, job_id, *, stage, job, task=None, template=None):
        """Which configured workers can serve THIS stage of THIS Job.

        THE OPERANDS ARE THE SUBMITTED ONES. The first cut of this adapter
        built the Job's input digest and every stage's profile OUT OF the
        implementation worker it was about to compare them against, so the
        comparison could not fail and a review stage was judged by the
        implementation worker's profile. What the selector exists to decide is
        whether the configured pool can serve the SPECIFICATION being
        re-attempted -- so the caller supplies that specification and this
        passes it through untouched.

        `task` IS THE JOB'S OWN TASK DOCUMENT WHEN THE CALLER HOLDS IT, which
        a creation does and nothing else does. The selector composes the
        document a worker would serve the Job under from that task, and for a
        Job being created the `template_jobs` row it would otherwise be read
        from does not exist yet -- see `creation._servable`. `None` is every
        other caller and every deployment that composes no per-Job task: the
        selector then compares the installed document, unchanged.
        """
        from tools import stage_execution

        configured = self._configuration()
        binding = self.binding_of(job_id)
        if binding is None:
            return []
        try:
            compatible = stage_execution.servable_workers(
                configured, binding, dict(stage, job_id=job_id), job, task,
                template_version=template)
        except ContractRefusal:
            # THE SELECTOR'S OWN REFUSAL IS AN ANSWER HERE, not a failure.
            # `_job_workers` refuses when nothing can serve the stage, and
            # the caller's rule is "an empty answer refuses" -- so this
            # reports what the scheduler found rather than re-wording it.
            return []
        return [one["worker_id"] for one in compatible]


# 07Y: THE PENDING UPGRADES THAT HOLD CONFIGURATION PUBLICATION, each with what its refusal says and the command that
# finishes it, built from the operands its intent recorded (`pool.template`; a placeholder only where none was).
_PENDING = {"runtime": ("runtime-upgrade.json", "finish the pending runtime upgrade before publishing configuration"),
            "policy": ("pool-policy-transition.json",
                       "retry the pending pool transition-policy before publishing configuration"),
            "image": ("worker-image-upgrade.json", "retry the pending pool upgrade-image before publishing configuration")}


def pending_refusal(root, kind):
    """The guard's refusal for one pending upgrade, carrying its retry as an argv exit."""
    from baton_v12.worker_manager.integration_retirement import _exit
    from tools import instance, pool
    name, said = _PENDING[kind]
    try:
        intent = json.loads((Path(root) / name).read_bytes())
    except (OSError, ValueError):
        intent = {}
    chosen = (intent.get("selection") if type(intent) is dict else None) or {}
    selector = instance.layout(str(root))["instance"]
    if kind == "image":
        words = ["pool", "upgrade-image", "--instance", selector] + [
            word for flag, key in (("--worker-id", "worker"), ("--from-image", "from_image"), ("--image", "image"),
                                   ("--cli-build", "cli_build"), ("--source", "source"))
            for word in (flag, chosen.get(key) or "<" + flag[2:] + ">")]
    elif kind == "policy":
        words = ["pool", "transition-policy", "--instance", selector, "--request-id",
                 chosen.get("operation") or "<request-id>", "--expected-configuration",
                 chosen.get("expected_configuration") or "<expected-configuration>"]
    else:
        # The intent records the runtime's digest, not where its directory is, nor the selection file's path.
        words = ["upgrade", "--instance", selector, "--distro", "<distro>"] + (
            ["--worker-images", "<worker-images.json>"] if type(intent) is dict and intent.get("workers") else [])
    command, fill = pool.template(words)
    refusal = BindingRefusal(said)
    refusal.exits = [_exit("retry", command, "finish the pending " + {"runtime": "runtime upgrade", "policy":
                     "policy transition", "image": "image upgrade"}[kind] + " with its recorded operands", fill)]
    return refusal
