"""W361912 — creating an ordinary Job from a versioned template.

WHAT THESE CASES ARE ABOUT. `creation.create_template_job` composes four
owners over one real disposable Job store: it reserves an identity, authorizes
a Work, publishes a deployment binding, asks the selector whether the result
can be served, takes the submission through W361910's accepted consumption
contract and records it. So the cases drive the REAL store -- the reservation
rows, the journal, `submission.submit`, the projection -- and fake only the
three owners that live in other processes' files.

AND THE ONE THING A SUBMISSION CANNOT IDENTIFY. W361910's acceptance review:
"Task statement, acceptance and work scope can differ without changing the
legacy submission; a submission signature alone is therefore insufficient to
identify that complete selected intent." `ChangedIntent` below drives exactly
that: two requests whose normalized submissions are byte-identical and whose
resolutions are not, where `submission.submit` would replay and this operation
must refuse.
"""

import json
import uuid
import hashlib
import threading
import unittest
from contextlib import contextmanager

from baton_v12.contracts import ContractRefusal, digest
from baton_v12.job_manager import (create_template_job, created_job_of,
                                   created_job_rows, stage_rows, stages_of,
                                   status, submit, templates)
from baton_v12.job_manager import creation, documents, execution_limits
from baton_v12.job_manager.creation import resolution_of
from baton_v12.job_manager.submission import (boundary_seconds,
                                              execution_limits_of,
                                              submission_of)

if __package__:
    from .fixtures import (NOW, UUID, WORK_A, FakeOperations, JobManagerCase,
                           job, stage, submission)
else:
    from fixtures import (NOW, UUID, WORK_A, FakeOperations, JobManagerCase,
                          job, stage, submission)

TASK = "w361912-a"
def fixture_uuid(name):
    # Stable test operands only. Production clients use OS randomness.
    return str(uuid.UUID(bytes=hashlib.sha256(name.encode()).digest()[:16], version=4))


JOB = fixture_uuid("job-w361912-a")
STATEMENT = "Create ordinary Jobs through manager-owned template admission."
CRITERION = "A created Job is recorded, bound and servable."
WORK_SCOPE = ("v12/python/src/baton_v12/job_manager/creation.py",)
TEST_SCOPE = ("v12/python/tests/job_manager/test_creation.py",)
INPUT = "sha256:" + "1" * 64
POLICY = "sha256:" + "2" * 64
IMPLEMENTATION_PROFILE = "sha256:" + "a" * 64
REVIEW_PROFILE = "sha256:" + "b" * 64
PRODUCER = "implementation-worker"
REVIEWER = "review-worker"

# The identity every stand-in answers for, rebound per case to that case's own
# disposable root -- `test_fresh_attempt`'s rule, and for its reason: a
# fixture declaring a fictional path would be declaring another deployment.
CURRENT = {}
STAND_IN = {"root": "/does/not/exist", "job_store": "/does/not/exist/jobs",
            "control_store": "/does/not/exist/control",
            "authority_store": "/does/not/exist/authority",
            "authority_uuid": UUID}


def request(**named):
    from tests.job_manager.project_fixture import PROJECT
    held = {"schema": creation.PROJECT_REQUEST_SCHEMA, "project_uuid": PROJECT,
            "task": {"task_id": TASK, "statement": STATEMENT},
            "source_selection": creation.INSTALLED_SOURCE,
            "scope": {"work": list(WORK_SCOPE), "tests": list(TEST_SCOPE)},
            "acceptance": [CRITERION]}
    held.update(named)
    if type(held.get("task")) is dict and "task_id" in held["task"]:
        held["task"].setdefault("job_id", fixture_uuid("job-" + held["task"]["task_id"]))
    return held


class FakeDerivation:
    """What the deployment says about the workers it installed."""

    def __init__(self, work_id=None, input_digest=INPUT,
                 policy_digest=POLICY, profiles=None, identity=None,
                 refusal=None, task=None):
        self.derive_work_id = work_id is None
        self.answer = {
            "work_id": WORK_A if work_id is None else work_id, "input_digest": input_digest,
            "policy_digest": policy_digest,
            "profiles": {"implementation": {
                             "profile_name": "reference",
                             "profile_digest": IMPLEMENTATION_PROFILE},
                         "review": {"profile_name": "reviewer",
                                    "profile_digest": REVIEW_PROFILE}}
            if profiles is None else profiles}
        self.refusal = refusal
        self.calls = 0
        self.selections = []
        # W363066: WHETHER THIS DEPLOYMENT COMPOSES A PER-JOB TASK AT ALL.
        # `None` is the deployment that does not -- four answered members, and
        # its Jobs run the installed task exactly as every Job did before
        # that Work. A composer is a callable so a case can see the selection
        # it was handed.
        self.task = task
        self._identity = identity

    def instance(self):
        return self._identity or CURRENT.get("identity") or STAND_IN

    def derived(self, selection=None):
        self.calls += 1
        if selection is not None:
            self.selections.append(json.loads(json.dumps(selection)))
        if self.refusal is not None:
            raise self.refusal
        held = json.loads(json.dumps(self.answer))
        if self.derive_work_id and selection is not None and selection["job_id"] != JOB and held["work_id"] == WORK_A:
            held["work_id"] = creation.generated_work_id(UUID, selection["job_id"])
        if selection is None or self.task is None:
            return held
        return dict(held, **self.task(selection))


class FakeAuthorization:
    """One Work, and a record of whether anything was created.

    W29401: `labels` is what the EXISTING Work carries -- the member the real
    `project_work` projects -- and `created` records the labels each creation
    was asked for, because the operand reaching the port is the point.
    """

    def __init__(self, state="open", known=True, identity=None, labels=(),
                 minted=None):
        self.state = state
        self.known = known
        self.created = []
        self.labels = list(labels)
        # THE PROVENANCE (W385292): the operation identity the Work's creation
        # record carries, as `Authority.work_creation` answers it. `None` is a
        # Work this fake was handed as somebody else's, whatever it carries.
        self.minted = minted
        self._identity = identity

    def instance(self):
        return self._identity or CURRENT.get("identity") or STAND_IN

    def work_of(self, work_id):
        if not self.known:
            return None
        return {"work_id": work_id, "state": self.state, "phase": "queued",
                "labels": list(self.labels)}

    def create_work(self, work_id, *, operation_id, labels=()):
        self.created.append((work_id, operation_id, tuple(labels)))
        self.known = True
        self.labels = sorted(labels)
        self.minted = operation_id
        return {"work_id": work_id, "state": "open", "phase": "queued",
                "labels": list(self.labels)}

    def minted_by(self, work_id):
        """The creation record, shaped as `Authority.work_creation` shapes it."""
        if not self.known or self.minted is None:
            return None
        return {"work_id": work_id, "operation_id": self.minted,
                "kind": "trusted-bootstrap", "scope": "scope:deployment",
                "at": "2026-11-19T00:00:00.000Z"}


class RacingAuthorization(FakeAuthorization):
    """A Work that appears BETWEEN this creation's pre-reservation check and
    its authorization: absent on the first read, somebody's on every read
    after. The interleaving is simulated at the port, not raced live."""

    def __init__(self, minted=None, labels=("v12",)):
        super().__init__(labels=labels, minted=minted)
        self.reads = 0

    def work_of(self, work_id):
        self.reads += 1
        if self.reads == 1:
            return None
        return super().work_of(work_id)


class FakeBinding:
    """The deployment, with the new-Job bind recorded rather than performed."""

    def __init__(self, bound=(), serving=None, work_id=WORK_A,
                 identity=None, refusal=None):
        self.bound = {one: {"job_id": one, "job_work_id": work_id,
                            "source_worker_id": PRODUCER}
                      for one in bound}
        self._serving = ({"implementation": [PRODUCER],
                          "review": [REVIEWER]}
                         if serving is None else serving)
        self._work_id = work_id
        self.created = []
        self.asked = []
        self.tasks = []
        self.refusal = refusal
        self._identity = identity

    def instance(self):
        return self._identity or CURRENT.get("identity") or STAND_IN

    def binding_of(self, job_id):
        return self.bound.get(job_id)

    def create_binding(self, job_id, *, work_id, template_version):
        if self.refusal is not None:
            raise self.refusal
        self.created.append((job_id, work_id, template_version))
        self.bound[job_id] = {"job_id": job_id, "job_work_id": work_id,
                              "source_worker_id": PRODUCER}
        return self.bound[job_id]

    def serving(self, job_id, *, stage, job, task=None, template=None):
        # THE FAKE RECORDS WHAT IT WAS ASKED, because the operands are the
        # point: a case asserts the DERIVED digests and each stage's OWN
        # profile reached this port rather than the implementation's twice.
        #
        # W361912: AND THE TASK, which the real port needs because the
        # selector composes the document a worker would serve this Job under
        # from it -- and the row it would otherwise be read from is not
        # written until after this question is answered. Recorded rather than
        # used: what this fake decides is still only the configured answer.
        self.asked.append((job_id, dict(stage), dict(job)))
        self.tasks.append(task)
        self.templates = getattr(self, "templates", []) + [template]
        return list(self._serving.get(stage["kind"], ()))


class FakeOwnership:
    """The instance guard, recorded rather than taken."""

    def __init__(self, holder="control.sqlite3", refusal=None, running=None,
                 lock=None, overlap=None, identity=None, between=None):
        self.holder = holder
        self.refusal = refusal
        self.held_count = 0
        self.released = 0
        self.running = set() if running is None else running
        self.lock = threading.Lock() if lock is None else lock
        self.overlap = overlap
        self.between = between
        self._identity = identity

    def instance(self):
        return self._identity or CURRENT.get("identity") or STAND_IN

    @contextmanager
    def held(self):
        if self.refusal is not None:
            raise self.refusal
        self.held_count += 1
        try:
            yield self
        finally:
            self.released += 1

    @contextmanager
    def invocation(self, job_id):
        with self.lock:
            if job_id in self.running:
                if self.overlap is not None:
                    self.overlap.set()
                raise ContractRefusal(
                    "refused", "precondition",
                    f"another creation of {job_id!r} is in flight")
            self.running.add(job_id)
        try:
            if self.between is not None:
                self.between()
            if self.overlap is not None:
                self.overlap.wait(timeout=20)
            yield
        finally:
            with self.lock:
                self.running.discard(job_id)


class CreationCase(JobManagerCase):
    """One real Job store, one strict operations fake, four stand-in owners."""

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.acts = FakeOperations()
        self.stand_in = dict(STAND_IN, root=self.root,
                             job_store=self.job_path,
                             control_store=self.control_path)
        held = CURRENT.get("identity")
        CURRENT["identity"] = self.stand_in
        self.addCleanup(CURRENT.__setitem__, "identity", held)
        from tests.job_manager.project_fixture import ProjectAdmission
        self.project_admission = ProjectAdmission(self.root, UUID)
        self.derivation = FakeDerivation()
        self.authorization = FakeAuthorization()
        self.binding = FakeBinding()
        self.ownership = FakeOwnership()

    def created(self, **named):
        held = {"request": request(), "derivation": self.derivation,
                "authorization": self.authorization,
                "binding": self.binding, "ownership": self.ownership,
                "project_admission": self.project_admission}
        held.update(named)
        return create_template_job(self.jobs, self.acts, **held)

    def refused(self, **named):
        with self.assertRaises(ContractRefusal) as caught:
            self.created(**named)
        return caught.exception

    def rows(self):
        return [dict(one) for one in created_job_rows(self.jobs)]


class TheCreation(CreationCase):
    """What one ordinary creation actually does."""

    def test_the_answer_names_the_job_its_work_and_its_stages(self):
        held = self.created()
        self.assertEqual(held["job_id"], JOB)
        self.assertEqual(held["work_id"], WORK_A)
        self.assertEqual(held["submission_id"], f"sub-{JOB}")
        self.assertEqual(held["stages"],
                         [f"{JOB}/implementation", f"{JOB}/review"])
        self.assertEqual(held["recorded_at"], NOW)

    def test_the_job_is_really_recorded_and_its_stages_gated(self):
        """THE STORE IS THE PROOF, not the answer document.

        A creation that composed a correct-looking answer and recorded
        nothing would pass every assertion about its own return value.
        """
        self.created()
        self.assertEqual([row["stage_id"] for row in stage_rows(self.jobs)],
                         [f"{JOB}/implementation", f"{JOB}/review"])
        document = status(self.jobs, self.acts, observed_at=NOW)
        states = {one["stage_id"]: one["state"]
                  for entry in document["jobs"] for one in entry["stages"]}
        self.assertEqual(states, {f"{JOB}/implementation": "queued",
                                  f"{JOB}/review": "blocked"})

    def test_both_stages_run_under_the_one_derived_work(self):
        self.created()
        rows = {one["kind"]: one for one in stages_of(self.jobs, JOB)}
        self.assertEqual(rows["implementation"]["work_id"], WORK_A)
        self.assertEqual(rows["review"]["work_id"], WORK_A)

    def test_every_digest_comes_from_the_deployment_and_none_from_the_request(
            self):
        """THE WHOLE POINT OF THE OPERATION, asserted as an absence.

        The request carries no input digest, no policy digest, no profile and
        no Work. Each one appears in the recorded Job because the derivation
        port answered it.
        """
        written = json.dumps(request())
        for member in ('"source"', '"input_digest"', '"policy_digest"',
                       '"profiles"', '"work_id"', '"profile_digest"',
                       '"profile_name"', '"stages"'):
            self.assertNotIn(member, written,
                             f"{member} must not be an operator's to supply")
        held = self.created()
        self.assertEqual(held["source"],
                         {"input_digest": INPUT, "policy_digest": POLICY})
        rows = {one["kind"]: one for one in stages_of(self.jobs, JOB)}
        self.assertEqual(rows["implementation"]["profile_digest"],
                         IMPLEMENTATION_PROFILE)
        self.assertEqual(rows["review"]["profile_digest"], REVIEW_PROFILE)
        self.assertEqual(rows["implementation"]["profile_name"], "reference")
        self.assertEqual(rows["review"]["profile_name"], "reviewer")

    def test_the_two_scopes_stay_separate_through_the_creation(self):
        """R3 OF THE RESOLVER, PRESERVED BY ITS CONSUMER.

        The selected work scope is product source here and the test scope is
        a test path, and only the second reaches `test_scope`.
        """
        held = self.created()
        self.assertEqual(held["scope"],
                         {"work": list(WORK_SCOPE),
                          "tests": list(TEST_SCOPE)})
        stored = json.loads(submission_of(self.jobs,
                                          f"sub-{JOB}")["document"])
        self.assertEqual(stored["jobs"][0]["test_scope"], list(TEST_SCOPE))
        for path in WORK_SCOPE:
            self.assertNotIn(path, stored["jobs"][0]["test_scope"])

    def test_the_statement_and_acceptance_survive_where_the_submission_cannot(
            self):
        held = self.created()
        self.assertEqual(held["task"]["statement"], STATEMENT)
        self.assertEqual(held["acceptance"], [CRITERION])
        stored = json.loads(submission_of(self.jobs,
                                          f"sub-{JOB}")["document"])
        self.assertNotIn(STATEMENT, json.dumps(stored))
        self.assertNotIn(CRITERION, json.dumps(stored))

    def test_the_answer_carries_the_full_resolution_and_its_digest(self):
        held = self.created()
        stored = resolution_of(self.jobs, JOB)
        self.assertEqual(held["resolution_digest"],
                         templates.resolution_digest(stored))
        self.assertEqual(stored["task"]["statement"], STATEMENT)
        self.assertEqual(stored["acceptance"], [CRITERION])
        self.assertIsNone(resolution_of(self.jobs, fixture_uuid("job-nobody-created")))
        self.assertEqual(held["template"]["version"],
                         templates.IMPLEMENTATION_REVIEW)
        self.assertEqual(held["template"]["origin"], "configured-default")

    def test_an_explicit_template_selection_travels_and_is_shown(self):
        held = self.created(request=request(
            template=templates.IMPLEMENTATION_REVIEW))
        self.assertEqual(held["template"]["origin"], "request")
        self.assertEqual(held["template"]["version"],
                         templates.IMPLEMENTATION_REVIEW)

    def test_the_reservation_is_durable_and_records_the_digest(self):
        held = self.created()
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["job_id"], JOB)
        self.assertEqual(rows[0]["state"], "created")
        self.assertEqual(rows[0]["resolution_digest"],
                         held["resolution_digest"])
        self.assertEqual(rows[0]["template_version"],
                         templates.IMPLEMENTATION_REVIEW)
        self.assertEqual(rows[0]["work_id"], WORK_A)
        self.assertIsNotNone(rows[0]["created_at"])
        self.assertEqual(created_job_of(self.jobs, JOB)["job_id"], JOB)
        self.assertIsNone(created_job_of(self.jobs, fixture_uuid("job-nobody-created")))

    def test_the_work_is_reused_rather_than_created(self):
        held = self.created()
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(self.authorization.created, [])

    def test_single_job_lookup_contains_a_corrupt_task_row(self):
        self.created()
        self.jobs._connection.execute(
            "UPDATE template_jobs SET task_document = '' WHERE job_id = ?",
            (JOB,))
        # An absent unrelated Job stays absent; enumeration and the corrupt
        # Job's own full-row lookup still report the integrity fault.
        self.assertIsNone(created_job_of(self.jobs, fixture_uuid("unrelated")))
        for read in (lambda: created_job_of(self.jobs, JOB),
                     lambda: created_job_rows(self.jobs)):
            with self.assertRaises(ContractRefusal) as caught:
                read()
            self.assertEqual((caught.exception.category, caught.exception.code),
                             ("integrity", "schema"))
            self.assertIn("task_document is durable text", caught.exception.message)

    def test_resolution_reads_keep_their_integrity_check_with_a_corrupt_task(self):
        from baton_v12.job_manager import creation, verification_profiles

        self.created()
        expected = creation.resolution_of(self.jobs, JOB)
        self.jobs._connection.execute(
            "UPDATE template_jobs SET task_document = '' WHERE job_id = ?", (JOB,))
        self.assertEqual(creation.resolution_of(self.jobs, JOB), expected)
        self.assertIsNone(verification_profiles.for_job(self.jobs, JOB))
        self.jobs._connection.execute(
            "UPDATE template_jobs SET resolution_digest = ? WHERE job_id = ?",
            ("sha256:" + "0" * 64, JOB))
        with self.assertRaises(ContractRefusal):
            creation.resolution_of(self.jobs, JOB)

    def test_corrupt_task_does_not_open_the_design_approval_gate(self):
        from baton_v12.job_manager import projection, role_contract

        self.created()
        self.jobs._connection.execute(
            "UPDATE template_jobs SET task_document = '', template_version = ? WHERE job_id = ?",
            (role_contract.DESIGN_TEMPLATE_2, JOB))
        gate = projection._design_gate(self.jobs, {
            "job_id": JOB, "stage_id": JOB + "/implementation", "kind": "implementation"})
        self.assertEqual(gate["state"], "design-approval")
        self.assertFalse(gate["open"])

    def test_a_work_that_does_not_exist_yet_is_created_replayably(self):
        self.authorization.known = False
        held = self.created(authorization=self.authorization)
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(
            self.authorization.created,
            [(WORK_A, creation.work_operation_id(JOB, WORK_A), ())])

    def test_the_binding_is_published_through_its_owner(self):
        held = self.created()
        self.assertEqual(self.binding.created,
                         [(JOB, WORK_A, templates.IMPLEMENTATION_REVIEW)])
        self.assertEqual(held["binding"]["job_id"], JOB)

    def test_a_binding_already_configured_is_used_rather_than_added(self):
        self.binding = FakeBinding(bound=(JOB,))
        held = self.created(binding=self.binding)
        self.assertEqual(self.binding.created, [])
        self.assertEqual(held["binding"]["job_id"], JOB)

    def test_the_selector_is_asked_for_every_stage_with_its_own_profile(self):
        """THE OPERANDS ARE THE SUBMITTED ONES, per stage.

        `_job_workers` was corrected for deriving compatibility from the
        implementation kind alone, which reserved a review worker on another
        Work. This asserts both kinds were asked, each with its own profile.
        """
        held = self.created()
        asked = {stage["kind"]: (stage, job)
                 for _job_id, stage, job in self.binding.asked}
        self.assertEqual(sorted(asked), ["implementation", "review"])
        self.assertEqual(asked["implementation"][0]["profile_digest"],
                         IMPLEMENTATION_PROFILE)
        self.assertEqual(asked["review"][0]["profile_digest"], REVIEW_PROFILE)
        for _kind, (_stage, entry) in asked.items():
            self.assertEqual(entry["input_digest"], INPUT)
            self.assertEqual(entry["policy_digest"], POLICY)
        self.assertEqual(held["servable"],
                         {"implementation": [PRODUCER], "review": [REVIEWER]})

    def test_the_instance_guard_is_held_for_the_whole_creation(self):
        self.created()
        self.assertEqual(self.ownership.held_count, 1)
        self.assertEqual(self.ownership.released, 1)

    def test_the_derivation_is_read_exactly_once_inside_the_guard(self):
        """CORRECTED. Review 2026-10-26T19-22-51Z R2.

        The first candidate read the derivation twice -- once to compose the
        operands and once inside the guard -- and compared the two. That
        comparison is how a replay came to depend on a fact the caller never
        stated. Nothing is composed outside the guard now, so there is one
        reading and nothing to compare it with.
        """
        self.created()
        self.assertEqual(self.derivation.calls, 1)
        self.assertEqual(self.ownership.held_count, 1)


class TheSelectedResultContractIsAdmittedBeforeAnyEffect(CreationCase):
    """W385331, review 2026-11-20T23-15-20Z C1 (DESIGN, development
    role-contract admission): a handoff-capable template holds every
    configured lane's ACTUAL declarations to the selected contract BEFORE the
    reservation, the Work and the binding; the baseline workflow asks nothing
    new."""

    HANDOFF = "baton.v12.job-template.implementation-review/3"

    def test_new_revision_requires_new_lane_declarations_and_replays(self):
        from baton_v12.job_manager import role_contract
        version = role_contract.PROPOSAL100M_TEMPLATE
        caught = self.refused(request=request(template=version), derivation=self.stating(self.contract_declarations()))
        self.assertIn("declares a different result contract", str(caught))
        self.nothing_happened()
        self.HANDOFF = version
        selected = request(template=version)
        derivation = self.stating(self.contract_declarations())
        first = self.created(request=selected, derivation=derivation)
        second = self.created(request=selected, derivation=derivation)
        self.assertEqual(first, second)
        self.assertEqual(first["template"]["version"], version)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(set(self.binding.templates), {version})

    def contract_declarations(self):
        from baton_v12.job_manager import role_contract

        outputs = role_contract.contract_for(self.HANDOFF)["outputs"]
        return {"implementation": {PRODUCER: [dict(one) for one in outputs]},
                "review": {REVIEWER: [dict(one) for one in outputs]}}

    def legacy_declarations(self):
        from baton_v12.job_manager import role_contract

        proposal = dict(role_contract.contract_for(self.HANDOFF)["outputs"][0],
                        required=True)
        return {"implementation": {PRODUCER: [proposal]},
                "review": {REVIEWER: [proposal]}}

    def stating(self, declarations):
        derivation = FakeDerivation()
        if declarations is not None:
            derivation.answer["declarations"] = declarations
        return derivation

    def nothing_happened(self):
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.jobs._connection.execute(
            "SELECT count(*) FROM template_jobs").fetchone()[0], 0)
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.binding.asked, [])

    def test_a_3_creation_is_refused_before_any_effect_when_the_lanes_declare_the_legacy_output(self):
        caught = self.refused(
            request=request(template=self.HANDOFF),
            derivation=self.stating(self.legacy_declarations()))
        self.assertIn("declares a different result contract", str(caught))
        self.assertIn("implementation", str(caught))
        self.nothing_happened()

    def test_07R_P6_every_disagreeing_worker_is_named_with_the_templates_it_fits(self):
        """07R (P6, Drift 22): a `/4` creation over workers composed for `/3` is refused naming EVERY configured
        worker that disagrees, in every role (reviewers too), the installed templates they all fit and a retry the
        retained request file accepts (a new request file)."""
        from baton_v12.job_manager import role_contract
        declarations = self.contract_declarations()
        declarations["implementation"]["impl-tier-1"] = list(declarations["implementation"][PRODUCER])
        caught = str(self.refused(request=request(template=role_contract.PROPOSAL100M_TEMPLATE),
                                  derivation=self.stating(declarations)))
        self.assertIn("declares a different result contract", caught)
        retry = caught.index("Run `job create` again with --template implementation-review/3, with a NEW --request-file")
        self.assertIn("without the original --run-id (leave it out and one is generated, or pass a new "
                      '"$(uuidgen)")', caught)
        self.assertNotIn("--job-id", caught)
        # 07U: or the rebuild that serves the requested template, never a default.
        self.assertIn("; or rebuild each in place for implementation-review/4 (INSTALL.md, \"Rebuild workers for a "
                      "template\"), then run the same `job create` again", caught)
        self.assertNotIn("without --template", caught)
        listed = caught.replace('"', "'").index(
            "Every configured worker that disagrees fits " + self.HANDOFF + ", baton.v12.job-template.design-code/1: "
            "implementation: 'impl-tier-1', "
            + repr(PRODUCER) + "; review: " + repr(REVIEWER))
        self.assertLess(retry, listed)
        self.nothing_happened()

    def test_07U_legacy_workers_are_told_to_rebuild_for_3_when_3_is_requested(self):
        from baton_v12.job_manager import role_contract
        self.legacy_workers_are_told_to_rebuild_for(role_contract.HANDOFF_TEMPLATE, "implementation-review/3")

    def test_07U_legacy_workers_are_told_to_rebuild_for_4_when_4_is_requested(self):
        from baton_v12.job_manager import role_contract
        self.legacy_workers_are_told_to_rebuild_for(role_contract.PROPOSAL100M_TEMPLATE, "implementation-review/4")

    def legacy_workers_are_told_to_rebuild_for(self, version, short):
        """07U (Drift 22+33, review r1 concern 2): a legacy single-output worker serves no review turn under any
        template, so no template is offered as a fit (never `/1` or `/2`): the fix is rebuilding every disagreeing
        worker FOR THE REQUESTED TEMPLATE, so the same command succeeds after it."""
        caught = str(self.refused(request=request(template=version), derivation=self.stating(self.legacy_declarations())))
        self.assertIn("declares a different result contract than template '" + version + "'", caught.replace('"', "'"))
        self.assertIn("No other installed template of this shape fits every configured worker that disagrees; "
                      "rebuild each in place for " + short + " (INSTALL.md, \"Rebuild workers for a template\"), "
                      "then run the same `job create` again", caught)
        self.assertIn("implementation: " + repr(PRODUCER) + "; review: " + repr(REVIEWER), caught.replace('"', "'"))
        self.assertNotIn("implementation-review/1", caught)
        self.assertNotIn("implementation-review/2", caught)
        self.nothing_happened()

    def test_07R_P6_the_retry_survives_the_installed_diagnostic_bound_however_many_workers_disagree(self):
        """07R review r2: the installed CLI bounds a diagnostic (`command_errors.MAX_DIAGNOSTIC`); the retry comes
        before the worker list and the list is capped, so forty long-named workers never cut the fix off."""
        from baton_v12.job_manager import role_contract
        declarations = self.contract_declarations()
        for number in range(40):
            declarations["implementation"]["implementation-worker-with-a-long-name-%02d" % number] = list(
                declarations["implementation"][PRODUCER])
        caught = str(self.refused(request=request(template=role_contract.PROPOSAL100M_TEMPLATE),
                                  derivation=self.stating(declarations)))
        bound = 2048 - 3  # tools/command_errors.MAX_DIAGNOSTIC less its "..." (this group does not import tools)
        self.assertLess(caught.index('"$(uuidgen)")'), bound)
        self.assertLess(caught.index("with a NEW --request-file"), bound)
        self.assertIn(" and 33 more; review: " + repr(REVIEWER), caught.replace('"', "'"))
        self.nothing_happened()

    def test_a_3_creation_is_refused_when_the_deployment_states_no_declarations(self):
        caught = self.refused(request=request(template=self.HANDOFF),
                              derivation=self.stating(None))
        self.assertIn("states no worker declarations", str(caught))
        self.nothing_happened()

    def test_a_3_creation_against_the_contracts_own_declarations_proceeds(self):
        held = self.created(request=request(template=self.HANDOFF),
                            derivation=self.stating(
                                self.contract_declarations()))
        self.assertEqual(held["template"]["version"], self.HANDOFF)
        # AND THE SELECTOR WAS ASKED WITH THE SELECTED TEMPLATE, for every
        # stage, so the same compatibility is held at selection and dispatch.
        self.assertEqual(set(self.binding.templates), {self.HANDOFF})
        self.assertEqual(len(self.rows()), 1)

    def test_the_default_template_asks_nothing_new(self):
        held = self.created(derivation=self.stating(None))
        self.assertEqual(held["template"]["origin"], "configured-default")
        self.assertEqual(set(self.binding.templates), {None})
        # AND LEGACY DECLARATIONS ARE NOT HELD TO THE BASELINE DESCRIPTOR:
        # every installed instance declares the proven single output.
        self.created(request=request(task={"task_id": "second-task",
                                           "statement": STATEMENT},
                                     template="baton.v12.job-template."
                                              "implementation-review/2"),
                     derivation=self.stating(self.legacy_declarations()))


class ReplayAndIdentity(CreationCase):
    """One identity, one creation, and what a second request is told."""

    def test_the_same_request_replays_its_recorded_answer(self):
        first = self.created()
        created = len(self.binding.created)
        second = self.created()
        self.assertEqual(second, first)
        self.assertEqual(len(self.binding.created), created,
                         "a replay publishes no second binding")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)],
                         [JOB, JOB])

    def test_a_replay_asks_no_owner_anything(self):
        """A COMPLETED CREATION CANNOT START REFUSING LATER.

        `fresh_attempt.admit`'s rule: re-deriving a recorded operation's
        preconditions means the deployment moving on turns a finished act
        into a refusal. So a replay answers before the guard is taken.

        AND THE ASSERTIONS ARE REAL NOW. Review R2: the first version of this
        case reset `derivation.calls` and never asserted it, so its own
        comment promised more than the code delivered. Every counter it
        resets is checked.
        """
        first = self.created()
        self.derivation.calls = 0
        self.ownership.held_count = 0
        self.binding.asked.clear()
        self.authorization.known = False
        self.binding.refusal = ContractRefusal("refused", "precondition",
                                               "the deployment moved on")
        second = self.created()
        self.assertEqual(second, first)
        self.assertEqual(self.derivation.calls, 0)
        self.assertEqual(self.ownership.held_count, 0)
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.binding.asked, [])

    def test_an_identity_an_ordinary_submission_holds_refuses(self):
        submit(self.jobs, submission(submission_id="sub-other",
                                     jobs=[job(JOB, stages=[
                                         stage("implementation", WORK_A)])]))
        caught = self.refused()
        self.assertIn(JOB, caught.message)
        self.assertIn("already recorded", caught.message)
        self.assertEqual(self.binding.created, [],
                         "nothing is published for a refused creation")
        self.assertEqual(self.authorization.created, [])

    def test_a_submission_identity_another_document_recorded_refuses(self):
        submit(self.jobs, submission(submission_id=f"sub-{JOB}",
                                     jobs=[job(fixture_uuid("job-elsewhere"), stages=[
                                         stage("implementation", WORK_A)])]))
        caught = self.refused()
        self.assertIn(f"sub-{JOB}", caught.message)
        self.assertEqual(self.binding.created, [])

    def test_a_chosen_submission_identity_is_used_and_derived_otherwise(self):
        held = self.created(request=request(
            task={"task_id": TASK, "statement": STATEMENT,
                  "submission_id": "sub-chosen"}))
        self.assertEqual(held["submission_id"], "sub-chosen")
        self.assertEqual(self.rows()[0]["submission_id"], "sub-chosen")

    def test_a_chosen_job_identity_is_used_and_derived_otherwise(self):
        self.assertEqual(request()["task"]["job_id"], JOB)
        held = self.created(request=request(
            task={"task_id": TASK, "statement": STATEMENT,
                  "job_id": fixture_uuid("job-chosen")}))
        self.assertEqual(held["job_id"], fixture_uuid("job-chosen"))

    def test_two_creations_sharing_one_submission_identity_refuse(self):
        self.created(request=request(
            task={"task_id": TASK, "statement": STATEMENT,
                  "submission_id": "sub-shared"}))
        caught = self.refused(request=request(
            task={"task_id": "w361912-b", "statement": STATEMENT,
                  "submission_id": "sub-shared"}))
        # THE JOURNAL ANSWERS FIRST AND NAMES THE SUBMISSION OPERATION, which
        # is the more actionable of the two refusals: the remedy is another
        # submission identity, and an operation's outcome is immutable.
        self.assertIn("sub-shared", caught.message)
        self.assertIn("another submission identity", caught.message)
        self.assertEqual(len(self.rows()), 1)

    def test_an_identity_a_fresh_attempt_reserved_refuses(self):
        """THE TWO RESERVATION RELATIONS SEE EACH OTHER.

        A creation and a retry are different intents and keep separate
        relations, and an identity either one holds is not free for the
        other -- which `_reserved` checks inside the same lock rather than
        discovering at `submit`.
        """
        submit(self.jobs, submission(submission_id="sub-prior",
                                     jobs=[job("job-prior", stages=[
                                         stage("implementation", WORK_A)])]))
        self.jobs._connection.execute(
            "INSERT INTO fresh_attempts (job_id, prior_job_id, "
            "prior_attempt_ids, work_id, submission_id, state, request, "
            "submission_signature, intended_at, admitted_at, incarnation) "
            "VALUES (?, 'job-prior', '[]', ?, 'sub-retry', 'intended', "
            "'{}', 'x', ?, NULL, 'jobs-1')", (JOB, WORK_A, NOW))
        caught = self.refused()
        self.assertIn("fresh attempt", caught.message)
        self.assertEqual(self.binding.created, [])

    def test_a_concurrent_creation_of_one_identity_is_one_creation(self):
        overlap = threading.Event()
        shared = FakeOwnership(running=set(), lock=threading.Lock(),
                               overlap=overlap)
        answers = []
        refusals = []

        def run():
            # THE SECOND STORE HANDLE IS OPENED AND CLOSED IN ITS OWN THREAD.
            # SQLite connections belong to the thread that made them, and a
            # handle registered for cleanup on the main thread would be closed
            # from the wrong one -- which is a defect in the case rather than
            # in the product.
            from baton_v12.job_manager import JobStore

            beside_store = JobStore.open(self.job_path, authority_uuid=UUID,
                                         incarnation="jobs-2",
                                         clock=self.clock)
            try:
                answers.append(create_template_job(
                    beside_store, self.acts,
                    request=request(), derivation=FakeDerivation(),
                    authorization=self.authorization, binding=self.binding,
                    ownership=shared, project_admission=self.project_admission))
            except ContractRefusal as caught:
                refusals.append(caught)
            finally:
                beside_store.close()

        beside = threading.Thread(target=run)
        beside.start()
        try:
            self.created(ownership=shared)
        except ContractRefusal as caught:
            refusals.append(caught)
        else:
            answers.append("first")
        overlap.set()
        beside.join(timeout=30)
        self.assertEqual(len(answers) + len(refusals), 2)
        self.assertEqual(len(refusals), 1, refusals)
        self.assertEqual(len(self.rows()), 1)
        self.assertLessEqual(len(self.binding.created), 1)


class ChangedIntent(CreationCase):
    """The acceptance sentence this Work exists to honour.

    W361910's acceptance review: "Task statement, acceptance and work scope
    can differ without changing the legacy submission; a submission signature
    alone is therefore insufficient to identify that complete selected
    intent."
    """

    def moved(self, **named):
        """One request differing ONLY in a member the submission never sees."""
        held = request()
        held.update(named)
        return held

    def test_a_changed_statement_is_a_different_creation(self):
        first = self.created()
        changed = self.moved(task={"task_id": TASK, "job_id": JOB,
                                   "statement": "something else entirely"})
        # THE SUBMISSIONS ARE BYTE-IDENTICAL, which is the whole difficulty.
        resolved = templates.resolve(
            {k: v for k, v in changed.items() if k not in ("source_selection", "project_uuid", "schema")}
            | {"schema": templates.REQUEST_SCHEMA}
            | {"task": {"job_id": JOB, "work_id": WORK_A,
                        "statement": "something else entirely"},
               "source": {"input_digest": INPUT, "policy_digest": POLICY}},
            configuration={"schema": templates.CONFIGURATION_SCHEMA,
                           "profiles": self.derivation.answer["profiles"]})
        self.assertEqual(resolved["submission"],
                         resolution_of(self.jobs, JOB)["submission"])
        self.assertNotEqual(templates.resolution_digest(resolved),
                            first["resolution_digest"])
        caught = self.refused(request=changed)
        self.assertIn("DIFFERENT request", caught.message)
        self.assertEqual(self.rows()[0]["resolution_digest"],
                         first["resolution_digest"],
                         "the recorded creation is untouched")

    def test_a_changed_acceptance_contract_is_a_different_creation(self):
        first = self.created()
        caught = self.refused(request=self.moved(
            acceptance=["a completely different requirement"]))
        self.assertIn("DIFFERENT request", caught.message)
        self.assertEqual(self.rows()[0]["resolution_digest"],
                         first["resolution_digest"])

    def test_a_changed_work_scope_is_a_different_creation(self):
        self.created()
        caught = self.refused(request=self.moved(
            scope={"work": ["v12/python/tools/job_manager.py"],
                   "tests": list(TEST_SCOPE)}))
        self.assertIn("DIFFERENT request", caught.message)

    def test_submit_alone_would_have_replayed_every_one_of_those(self):
        """THE CONTROL CASE, so the refusals above are not a coincidence.

        The same three changed requests produce one normalized submission, and
        `submission.submit` replays it -- which is correct for `submit` and is
        exactly why the reservation records the resolution digest.
        """
        self.created()
        document = resolution_of(self.jobs, JOB)["submission"]
        first = submit(self.jobs, document)
        again = submit(self.jobs, json.loads(json.dumps(document)))
        self.assertEqual(first, again)

    def test_a_changed_override_is_a_different_creation(self):
        self.created()
        caught = self.refused(request=self.moved(
            overrides={"execution_limits": {"provider_turn_seconds": 5400}}))
        self.assertIn("DIFFERENT request", caught.message)

    def test_a_changed_derivation_is_the_SAME_creation_and_replays(self):
        """CORRECTED, AND THIS IS R2 ITSELF.

        The first candidate treated the deployment's derived facts as part of
        the caller's intent, so an identical request repeated after the pool
        moved was refused as a different creation. The reviewer's probe did
        exactly this. What the caller asked for and what the deployment
        derived are two facts: the first identifies the creation, the second
        is recorded as its provenance.
        """
        first = self.created()
        moved = FakeDerivation(policy_digest="sha256:" + "9" * 64)
        second = self.created(derivation=moved)
        self.assertEqual(second, first)
        self.assertEqual(moved.calls, 0,
                         "a replay asks the deployment nothing at all")
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]["resolution_digest"],
                         first["resolution_digest"],
                         "the recorded provenance is the first creation's")


class WhatItRefusesBeforeAnyEffect(CreationCase):
    """Nothing is published for a request that cannot be honoured."""

    def test_a_request_this_operation_owns_refuses_before_any_derivation(self):
        """THE MEMBERS `_asked` OWNS COST THE DEPLOYMENT NOTHING.

        The schema, the task and the source selection are this operation's
        own contract, so a request malformed in one of them is refused before
        the deployment is asked to read its configuration at all.
        """
        for named in ({"schema": "baton.v12.job-template-request/9"},
                      {"task": {}}, {"task": {"task_id": TASK}},
                      {"task": {"statement": STATEMENT}},
                      {"task": {"task_id": "", "statement": STATEMENT}},
                      {"source_selection": "somewhere-else"},
                      {"whatever": 1}):
            with self.subTest(named=sorted(named)):
                caught = self.refused(request=self.request_with(named))
                self.assertIsInstance(caught, ContractRefusal)
        self.assertEqual(self.derivation.calls, 0,
                         "a request this operation owns costs nothing")
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.rows(), [])

    def test_an_over_long_statement_is_refused_before_its_request_file_is_retained(self):
        """08B review r1 item 5: the 32768-character bound holds where the request is first owned
        (`creation.intent_of`), so an over-long request leaves no retained file to be stuck on; the
        refusal names the fix: shorten it, a new request id and request file."""
        from pathlib import Path
        from baton_v12.job_manager import templates
        from tools.creation_ports import retain_request
        path = Path(self.root) / "too-long.json"
        with self.assertRaises(ContractRefusal) as caught:
            retain_request(request(task={"task_id": TASK, "statement": "s" * (templates.MAX_STATEMENT + 1)}), path=path)
        self.assertIn("at most 32768 characters and this is 32769", caught.exception.message)
        self.assertIn("a new request id (and a new --request-file", caught.exception.message)
        self.assertFalse(path.exists())
        retained, _ = retain_request(request(task={"task_id": TASK, "statement": "s" * templates.MAX_STATEMENT}), path=path)
        self.assertEqual(len(retained["task"]["statement"]), templates.MAX_STATEMENT)

    def test_a_request_the_resolver_owns_refuses_before_any_effect(self):
        """AND THE RESOLVER'S OWN MEMBERS REFUSE WITH NOTHING PUBLISHED.

        The two scopes, the acceptance list and the overrides are the
        accepted resolver's contract, reached rather than restated here --
        so these are refused one call later, after the derivation has been
        read and before any owner is mutated.
        """
        for named in ({"acceptance": []}, {"acceptance": None},
                      {"scope": {"work": [], "tests": []}},
                      {"scope": {"work": list(WORK_SCOPE)}},
                      {"scope": ["v12"]},
                      {"overrides": {"terminal_policy": "discard"}},
                      {"overrides": {"execution_limits": {
                          "provider_turn_seconds": 0}}},
                      {"template": "baton.v12.job-template.nope/1"}):
            with self.subTest(named=sorted(named)):
                caught = self.refused(request=self.request_with(named))
                self.assertIsInstance(caught, ContractRefusal)
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.rows(), [])
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])

    def request_with(self, named):
        held = request()
        held.update(named)
        return held

    def test_a_request_that_is_not_a_document_refuses(self):
        for value in (None, [], "a request", 1):
            with self.subTest(value=value):
                self.refused(request=value)

    def test_an_absent_owner_port_refuses_naming_it(self):
        for member in ("derivation", "authorization", "binding", "ownership"):
            caught = self.refused(**{member: None})
            self.assertIn(member.replace("_", " "), caught.message.lower())

    def test_a_derivation_missing_a_member_refuses(self):
        for member in creation.DERIVATION_MEMBERS:
            held = FakeDerivation()
            del held.answer[member]
            with self.subTest(member=member):
                caught = self.refused(derivation=held)
                self.assertIn(member, caught.message)
        self.assertEqual(self.rows(), [])

    def test_a_derivation_answering_a_malformed_profile_refuses(self):
        for profiles in ({}, {"implementation": None},
                         {"implementation": {"profile_name": "reference"}},
                         {"implementation": {"profile_name": None,
                                             "profile_digest": "x"}},
                         {"implementor": {"profile_name": "reference",
                                          "profile_digest": "x"}}):
            with self.subTest(profiles=sorted(profiles)):
                self.refused(derivation=FakeDerivation(profiles=profiles))
        self.assertEqual(self.rows(), [])

    def test_a_derivation_missing_the_review_profile_refuses(self):
        """AND IT REFUSES AT THE RESOLVER, naming the role.

        An invented profile is admitted by `documents` and only fails at
        `scheduler.reserve` as "no eligible review worker", long after the
        operator could tell why.
        """
        caught = self.refused(derivation=FakeDerivation(profiles={
            "implementation": {"profile_name": "reference",
                               "profile_digest": IMPLEMENTATION_PROFILE}}))
        self.assertIn("review", caught.message)
        self.assertEqual(self.rows(), [])

    def test_a_deployment_that_can_serve_no_stage_refuses(self):
        for serving in ({"implementation": [], "review": [REVIEWER]},
                        {"implementation": [PRODUCER], "review": []},
                        {}):
            self.setUp()
            with self.subTest(serving=sorted(serving)):
                caught = self.refused(
                    binding=FakeBinding(serving=serving))
                self.assertIn("ever run it", caught.message)
                # PAST THE RESERVATION, so it says so.
                self.assertIn("INCOMPLETE", caught.message)
                self.assertEqual(self.rows()[0]["state"], "intended")
                self.assertEqual(
                    [row["job_id"] for row in stage_rows(self.jobs)], [],
                    "no submission is recorded for an unservable Job")

    def test_a_closed_work_refuses_and_nothing_is_submitted(self):
        caught = self.refused(
            authorization=FakeAuthorization(state="closed"))
        self.assertIn("OPEN Work", caught.message)
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])

    def test_a_deployment_binding_another_work_refuses(self):
        self.binding = FakeBinding(bound=(JOB,), work_id="0000000a-W9")
        caught = self.refused(binding=self.binding)
        self.assertIn("0000000a-W9", caught.message)
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])

    def test_a_binding_owner_refusal_propagates_as_itself(self):
        """NOTHING IS CAUGHT AND TRANSLATED.

        `fresh_attempt._bound` catches nothing either, and W361910's R4
        review stated the rule: unexpected faults stay visible rather than
        being rewritten as "your deployment refused". A `BindingRefusal` is
        already an operator-facing sentence about the instance, so the thing
        it says reaches the operator unaltered -- and the reservation it
        leaves behind is what the next run continues from.
        """
        class _Owner(Exception):
            pass

        with self.assertRaises(_Owner) as caught:
            self.created(binding=FakeBinding(
                refusal=_Owner("install-inputs.json does not exist")))
        self.assertIn("install-inputs.json", str(caught.exception))
        self.assertEqual(self.rows()[0]["state"], "intended")
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])

    def test_no_broad_except_stands_between_a_fault_and_its_caller(self):
        """ASSERTED FROM THE SOURCE, not remembered.

        The one `except` this module may hold is the submission boundary's,
        which re-reports a `ContractRefusal` as the incomplete act it is.
        A catch-all anywhere on this path would turn this module's own
        defects into "your request is invalid".

        W29401 ADDS ONE MORE NAME AND NOT A CATEGORY. `_labels` validates a
        request's Work labels through the AUTHORITY's own
        `canonical_label_set`, which refuses with `authority.errors.Refusal`
        -- another owner's typed refusal about an operand THIS caller wrote.
        Re-reporting it as this module's `ContractRefusal` keeps one refusal
        vocabulary at this boundary, which is what every other member of a
        creation request already gets. It masks no programmer fault, because
        that helper raises `Refusal` for a malformed operand and for nothing
        else, and the catch-all prohibition below is unchanged.
        """
        import ast
        import pathlib as _pathlib

        source = _pathlib.Path(creation.__file__).read_text(encoding="utf-8")
        for node in ast.parse(source).body:
            if type(node) is not ast.FunctionDef:
                continue
            for piece in ast.walk(node):
                if type(piece) is not ast.ExceptHandler:
                    continue
                self.assertIsNotNone(piece.type,
                                      f"{node.name} holds a bare except")
                types = piece.type.elts if isinstance(piece.type, ast.Tuple) else [piece.type]
                for caught in types:
                    named = caught.attr if isinstance(caught, ast.Attribute) else getattr(caught, "id", None)
                    self.assertIn(named, ("ContractRefusal", "IntegrityError", "ValueError", "Refusal"),
                                  f"{node.name} catches {named}")

    def test_owners_answering_for_two_instances_refuse(self):
        caught = self.refused(binding=FakeBinding(
            identity=dict(STAND_IN, root="/another/instance")))
        self.assertIn("different deployments", caught.message)
        self.assertEqual(self.derivation.calls, 0)

    def test_an_owner_answering_for_another_authority_refuses(self):
        caught = self.refused(authorization=FakeAuthorization(
            identity=dict(self.stand_in, authority_uuid="f" * 32)))
        self.assertIn("Authority", caught.message)

    def test_a_guard_this_process_cannot_take_refuses_before_reserving(self):
        caught = self.refused(ownership=FakeOwnership(
            refusal=ContractRefusal("refused", "precondition",
                                    "a serving manager holds this instance")))
        self.assertIn("serving manager", caught.message)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.binding.created, [])


class AResourceRequestMustFitOneWorkersOwnBounds(CreationCase):
    """02O: a lane's ceiling is the per-member MAXIMUM across its workers, so
    a request can pass it while fitting none of them (a split maximum). The
    creation refuses that before any effect, naming the phase."""

    A = {"cpu_millis": 4000, "memory_bytes": 4 * 1024**3}
    B = {"cpu_millis": 2000, "memory_bytes": 8 * 1024**3}
    SPLIT = {"cpu_millis": 4000, "memory_bytes": 8 * 1024**3}

    def setUp(self):
        super().setUp()
        profiles = json.loads(json.dumps(self.derivation.answer["profiles"]))
        profiles["review"]["resource_bounds"] = self.SPLIT
        self.derivation.answer["profiles"] = profiles
        self.derivation.answer["worker_bounds"] = {
            "implementation": [{"cpu_millis": 2000, "memory_bytes": 4 * 1024**3}],
            "review": [self.A, self.B]}

    def asking(self, review):
        return request(overrides={"execution_limits": {
            "worker_resources": {"review": review}}})

    def test_a_split_maximum_request_is_refused_before_any_effect(self):
        caught = self.refused(request=self.asking(self.SPLIT))
        self.assertIn("no configured review worker's own resource bounds",
                      str(caught))
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.rows(), [])

    def test_a_request_one_worker_holds_is_created(self):
        self.created(request=self.asking(self.A))
        self.assertEqual(
            execution_limits_of(self.jobs, JOB)["requested"]["worker_resources"]["review"],
            self.A)


class TheGenerationAgreement(CreationCase):
    """R1 of the resolver, preserved THROUGH the operation.

    W361910's acceptance review: "W361912 owns those existing acceptance
    obligations and must preserve the generation agreement through its
    operation rather than treating a precheck as authority."
    """

    def newer_generation(self, provider=7200):
        from unittest import mock

        newer = dict(execution_limits.GENERATIONS[
            execution_limits.CURRENT_GENERATION])
        newer["provider_turn"] = provider
        moved = max(execution_limits.GENERATIONS) + 1
        return (mock.patch.dict(execution_limits.GENERATIONS,
                                {moved: newer}),
                mock.patch.object(execution_limits, "CURRENT_GENERATION",
                                  moved), moved)

    def test_the_created_job_reports_the_ceilings_the_store_gives_it(self):
        held = self.created()
        reported = (held["execution_limits"]["boundaries"]
                    ["provider_turn"]["seconds"])
        self.assertEqual(reported, 7200)
        self.assertEqual(boundary_seconds(self.jobs, JOB, "provider_turn"),
                         reported)
        self.assertEqual(
            execution_limits_of(self.jobs, JOB)["compatibility_generation"],
            held["execution_limits"]
            ["compatibility_generation"])

    def test_an_override_reaches_the_store_through_the_creation(self):
        held = self.created(request=request(overrides={
            "execution_limits": {"provider_turn_seconds": 5400}}))
        self.assertEqual(resolution_of(self.jobs, JOB)["submission"]["schema"],
                         documents.SUBMISSION_SCHEMA)
        self.assertEqual(boundary_seconds(self.jobs, JOB, "provider_turn"),
                         5400)
        self.assertEqual(
            execution_limits_of(self.jobs, JOB)["requested"],
            {"provider_turn_seconds": 5400, "worker_resources": {
                role: {"cpu_millis": 2000, "memory_bytes": 4294967296}
                for role in ("implementation", "review")}})

    def test_a_creation_under_a_moved_default_is_honest_about_it(self):
        """THE RESOLUTION IS COMPOSED AND CONSUMED INSIDE ONE OPERATION.

        So the generation the answer reports and the generation the store
        stamps are the same one by construction, which is what the resolver
        could only refuse about from outside.
        """
        generations, current, moved = self.newer_generation()
        with generations, current:
            held = self.created()
            self.assertEqual(
                held["execution_limits"]
                ["compatibility_generation"], moved)
            self.assertEqual(
                held["execution_limits"]["boundaries"]
                ["provider_turn"]["seconds"], 7200)
            self.assertEqual(
                boundary_seconds(self.jobs, JOB, "provider_turn"), 7200)
            self.assertEqual(
                execution_limits_of(self.jobs, JOB)[
                    "compatibility_generation"], moved)

    def test_the_consumption_contract_is_reached_rather_than_bypassed(self):
        """A STALE RESOLUTION CANNOT BE SUBMITTED BY THIS OPERATION.

        The generation is read at `submission_for_admission` time, so a
        default that moves between composing and consuming refuses with the
        reservation and the binding already published and NOTHING recorded.
        """
        from unittest import mock

        generations, current, moved = self.newer_generation()
        real = templates.submission_for_admission

        def moving(resolution, *, generation=None):
            with generations, current:
                return real(resolution, generation=generation)

        with mock.patch.object(templates, "submission_for_admission", moving):
            caught = self.refused()
        self.assertIn("no longer consumable", caught.message)
        self.assertIn(str(moved), caught.message)
        self.assertIn("INCOMPLETE", caught.message)
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])
        self.assertEqual(self.rows()[0]["state"], "intended")


class InterruptionAndRecovery(CreationCase):
    """What a crash between the cuts leaves, and how the next run finishes."""

    def test_a_creation_interrupted_after_the_binding_is_finished_by_a_rerun(
            self):
        """CUT B PUBLISHED, CUT C NOT. The intent row says so.

        The binding is inert while no Job exists, so what the operator sees
        is a reserved identity and a configured Job nothing selects -- and
        running the same request again records the submission and completes.
        """
        class _Interrupted(Exception):
            pass

        class _BindThenDie(FakeBinding):
            def serving(self, job_id, *, stage, job, task=None):
                raise _Interrupted("the process died after binding")

        dying = _BindThenDie()
        with self.assertRaises(_Interrupted):
            self.created(binding=dying)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "intended")
        self.assertIsNone(rows[0]["created_at"])
        self.assertEqual(rows[0]["incarnation"], "jobs-1")
        self.assertEqual(dying.created, [(JOB, WORK_A,
                                          templates.IMPLEMENTATION_REVIEW)])
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])
        # THE SAME REQUEST AGAIN, with the binding already published.
        held = self.created(binding=FakeBinding(bound=(JOB,)))
        self.assertEqual(held["job_id"], JOB)
        self.assertEqual(self.rows()[0]["state"], "created")
        self.assertEqual([row["stage_id"] for row in stage_rows(self.jobs)],
                         [f"{JOB}/implementation", f"{JOB}/review"])

    def test_a_new_incarnation_recovers_under_exclusive_ownership(self):
        class Interrupted(Exception):
            pass

        class Dying(FakeBinding):
            def create_binding(self, job_id, **kwargs):
                raise Interrupted()

        with self.assertRaises(Interrupted):
            self.created(binding=Dying())
        self.jobs.close()
        self.jobs = self.store(incarnation="jobs-other")
        held = self.created()
        self.assertEqual(held["job_id"], JOB)
        self.assertEqual(self.rows()[0]["holder"], "jobs-other@control.sqlite3")

    def test_the_same_incarnation_continues_its_own_interrupted_work(self):
        class _Interrupted(Exception):
            pass

        class _Dying(FakeBinding):
            def create_binding(self, job_id, *, work_id, template_version):
                raise _Interrupted("died holding the reservation")

        with self.assertRaises(_Interrupted):
            self.created(binding=_Dying())
        held = self.created()
        self.assertEqual(held["job_id"], JOB)
        self.assertEqual(self.rows()[0]["state"], "created")

    def test_a_reopened_store_replays_the_recorded_creation(self):
        """REPLAY SURVIVES A REOPEN, which is what makes it durable.

        The journal is in the store, not in this process, so a new store
        handle under a new incarnation answers the recorded creation.
        """
        first = self.created()
        self.jobs.close()
        again = self.store(incarnation="jobs-reopened")
        second = create_template_job(
            again, self.acts, request=request(),
            derivation=FakeDerivation(), authorization=self.authorization,
            binding=self.binding, ownership=self.ownership)
        self.assertEqual(second, first)
        self.assertEqual(len(created_job_rows(again)), 1)


class TheRetryContractIsPreserved(CreationCase):
    """A created Job is an ordinary Job, including for recovery."""

    def test_a_created_job_can_be_retried_by_the_existing_operation(self):
        """FRESH-ATTEMPT SEMANTICS ARE UNTOUCHED.

        `fresh_attempt._composed` copies the stored submission entry and
        renames it, so a Job this operation created carries forward exactly
        as a hand-submitted one does -- and this candidate adds no submission
        member for it to carry.
        """
        from baton_v12.job_manager.fresh_attempt import successor_of

        self.created()
        self.acts.frozen(f"{JOB}/implementation", "unable")
        self.assertEqual(successor_of(JOB), f"{JOB}-retry-2")
        stored = json.loads(submission_of(self.jobs,
                                          f"sub-{JOB}")["document"])
        self.assertEqual(sorted(stored["jobs"][0]),
                         sorted((*documents.JOB_MEMBERS, "execution_limits")))

    def test_the_legacy_hand_authored_submission_still_records(self):
        recorded = submit(self.jobs, submission())
        self.assertEqual(recorded["jobs"], ["job-a", "job-b"])
        self.created()
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(
            sorted(one["job_id"] for one in created_job_rows(self.jobs)),
            [JOB])


class OneIdentityHasOneOwnerAcrossEveryEntryPoint(CreationCase):
    """R1: the exclusion is symmetric or it is not an exclusion.

    review-2026-10-26T19-22-51Z: `creation._reserved` wrote `template_jobs`
    and `submission._unclaimed` consulted only `fresh_attempts`. The
    reviewer's probe interrupted a creation immediately after its binding was
    published, called the real `submit` with the reserved Job identity and a
    DIFFERENT document, and it SUCCEEDED -- after which the creation refused
    at its own submit with its Work authorization and binding stranded, while
    telling the operator that repeating the request would finish it.

    There are three entry points into one Job identity space: ordinary
    submission, fresh-attempt retry and template creation. Every pair is
    driven here, in both arrival orders.
    """

    def interrupted(self):
        """A creation stopped immediately after its binding was published."""
        class _Stop(Exception):
            pass

        class _BindThenDie(FakeBinding):
            def serving(self, job_id, *, stage, job, task=None):
                raise _Stop("the process died after binding")

        dying = _BindThenDie()
        with self.assertRaises(_Stop):
            self.created(binding=dying)
        self.assertEqual(self.rows()[0]["state"], "intended")
        return dying

    def foreign(self, submission_id="foreign-submission", job_id=None):
        return submission(submission_id=submission_id,
                          jobs=[job(job_id or JOB, stages=[
                              stage("implementation", WORK_A)])])

    def test_the_reviewers_counterexample_now_refuses(self):
        """THE EXACT PROBE, AND NOTHING IS STRANDED.

        The foreign submission is refused, the creation's own reservation is
        intact, and running the same request again FINISHES it -- which is
        what the incomplete report says will happen and what the first
        candidate could no longer honour.
        """
        self.interrupted()
        with self.assertRaises(ContractRefusal) as caught:
            submit(self.jobs, self.foreign())
        self.assertIn(JOB, caught.exception.message)
        self.assertIn("RESERVED by a template creation",
                      caught.exception.message)
        self.assertIn("strand", caught.exception.message)
        self.assertEqual([row["job_id"] for row in stage_rows(self.jobs)], [])
        # AND THE PROMISE IN THE INCOMPLETE REPORT IS TRUE.
        held = self.created(binding=FakeBinding(bound=(JOB,)))
        self.assertEqual(held["job_id"], JOB)
        self.assertEqual(self.rows()[0]["state"], "created")
        self.assertEqual([row["stage_id"] for row in stage_rows(self.jobs)],
                         [f"{JOB}/implementation", f"{JOB}/review"])

    def test_a_foreign_submission_reusing_the_reserved_submission_id_refuses(
            self):
        """BY SUBMISSION NAME AS WELL AS BY JOB NAME.

        A reservation owns both names -- `submission._unclaimed`'s own W358969
        R12 correction -- and the creation's operation identity is derived
        from the submission id, so a second writer taking that name for
        another Job would collide with it after the binding was published.
        """
        self.interrupted()
        with self.assertRaises(ContractRefusal) as caught:
            submit(self.jobs, self.foreign(submission_id=f"sub-{JOB}",
                                           job_id=fixture_uuid("job-elsewhere")))
        self.assertIn(f"sub-{JOB}", caught.exception.message)
        self.assertIn("template creation", caught.exception.message)

    def test_a_refused_intruder_does_not_poison_the_holders_journal(self):
        """THE REFUSAL IS ORDINARY, NOT DURABLE.

        `submission._unclaimed` says why in as many words: this operation
        identity is derived from the submission id, which belongs to the
        RESERVATION HOLDER, so sealing a refusal under it would let an
        intruder's rejected document permanently block the one submission the
        reservation exists to admit.
        """
        self.interrupted()
        for _attempt in range(2):
            with self.assertRaises(ContractRefusal):
                submit(self.jobs, self.foreign(submission_id=f"sub-{JOB}",
                                               job_id=fixture_uuid("job-elsewhere")))
        held = self.created(binding=FakeBinding(bound=(JOB,)))
        self.assertEqual(held["submission_id"], f"sub-{JOB}")
        self.assertEqual(self.rows()[0]["state"], "created")

    def test_the_exact_reserved_submission_still_consumes_the_reservation(
            self):
        """ONLY THE EXACT DOCUMENT PASSES, which is the other half.

        A conflict check that refused everything would also refuse the
        creation's own submit, which is the submission the reservation exists
        to admit.
        """
        dying = self.interrupted()
        del dying
        from baton_v12.job_manager.creation import resolution_of

        document = resolution_of(self.jobs, JOB)["submission"]
        recorded = submit(self.jobs, document)
        self.assertEqual(recorded["jobs"], [JOB])

    def test_a_fresh_attempt_cannot_take_a_reserved_creation_identity(self):
        """THE SECOND PAIR, and the symmetry R1 asked for.

        A retry reserves `fresh_attempts`; a creation reserves
        `template_jobs`. Neither may take the other's name — and this drives
        the REAL `fresh_attempt.admit` through its own suite's owner fakes
        rather than reproducing its insert here, because a case that
        reimplemented the rule would assert against its own copy of it.
        """
        self.interrupted()
        if __package__:
            from . import test_fresh_attempt as retry
        else:
            import test_fresh_attempt as retry
        from tests.job_manager.test_fresh_attempt import admit as admit_fresh_attempt

        # A FAILED PRIOR JOB FOR THE RETRY TO REPEAT, built by that suite's
        # own helper shape: an implementation stage whose freeze was `unable`,
        # which the projection reads as `exceptional`.
        submit(self.jobs, submission(
            submission_id="sub-prior",
            jobs=[job("job-prior", stages=[stage("implementation", WORK_A)])]))
        self.acts.frozen("job-prior/implementation", "unable")
        held = retry.CURRENT.get("identity")
        retry.CURRENT["identity"] = self.stand_in
        self.addCleanup(retry.CURRENT.__setitem__, "identity", held)
        with self.assertRaises(ContractRefusal) as caught:
            admit_fresh_attempt(
                self.jobs, self.acts, prior_job_id="job-prior",
                exclusion=retry.FakeExclusion(),
                authorization=retry.FakeAuthorization(),
                binding=retry.FakeBinding(), ownership=retry.FakeOwnership(),
                job_id=JOB)
        self.assertIn("RESERVED by a template creation",
                      caught.exception.message)
        self.assertIn("strand", caught.exception.message)
        # AND THE CREATION'S OWN RESERVATION IS UNTOUCHED.
        self.assertEqual(self.rows()[0]["state"], "intended")

    def test_a_creation_cannot_take_a_reserved_retry_identity(self):
        """AND THE SAME PAIR FROM THE OTHER SIDE."""
        submit(self.jobs, submission(submission_id="sub-prior",
                                     jobs=[job("job-prior", stages=[
                                         stage("implementation", WORK_A)])]))
        self.jobs._connection.execute(
            "INSERT INTO fresh_attempts (job_id, prior_job_id, "
            "prior_attempt_ids, work_id, submission_id, state, request, "
            "submission_signature, intended_at, admitted_at, incarnation) "
            "VALUES (?, 'job-prior', '[]', ?, ?, 'intended', '{}', 'x', ?, "
            "NULL, 'jobs-1')", (JOB, WORK_A, f"sub-{JOB}", NOW))
        caught = self.refused()
        self.assertIn("RESERVED by a fresh attempt", caught.message)
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.rows(), [])

    def test_a_recorded_ordinary_job_blocks_a_creation_of_that_identity(self):
        """THE THIRD PAIR. A recorded Job is not a reservation but it is
        certainly not free, and finding that out at `submit` would be finding
        it out with a Work and a binding already published."""
        submit(self.jobs, submission(submission_id="sub-other",
                                     jobs=[job(JOB, stages=[
                                         stage("implementation", WORK_A)])]))
        caught = self.refused()
        self.assertIn("already recorded", caught.message)
        self.assertEqual(self.binding.created, [])
        self.assertEqual(self.authorization.created, [])

    def test_a_creation_then_an_ordinary_submission_of_another_job_is_fine(
            self):
        """THE EXCLUSION IS ABOUT IDENTITY, NOT ABOUT ENTRY POINTS.

        An unrelated ordinary submission alongside a created Job is the
        ordinary case and must not be refused by any of this.
        """
        self.created()
        recorded = submit(self.jobs, submission())
        self.assertEqual(recorded["jobs"], ["job-a", "job-b"])


class TheReplayIsTheCallersIntent(CreationCase):
    """R2: immutable caller intent, and what still refuses.

    review-2026-10-26T19-22-51Z required both halves and named the hazard:
    "Do not weaken changed-intent checks merely to pass the replay case."
    """

    def moved(self, **named):
        held = request()
        held.update(named)
        return held

    def test_an_identical_request_replays_after_a_reopen(self):
        """THE JOURNAL IS IN THE STORE, not in this process."""
        first = self.created()
        self.jobs.close()
        again = self.store(incarnation="jobs-reopened")
        moved = FakeDerivation(input_digest="sha256:" + "7" * 64)
        second = create_template_job(
            again, self.acts, request=request(), derivation=moved,
            authorization=self.authorization, binding=self.binding,
            ownership=self.ownership)
        self.assertEqual(second, first)
        self.assertEqual(moved.calls, 0)

    def test_an_identical_request_replays_when_the_derivation_is_unavailable(
            self):
        """A RECORDED CREATION DOES NOT DEPEND ON THE POOL STILL ANSWERING.

        The deployment's configuration can be gone entirely and the creation
        this store performed is still the creation it performed.
        """
        first = self.created()
        broken = FakeDerivation(refusal=ContractRefusal(
            "refused", "precondition", "deployment.json does not exist"))
        self.assertEqual(self.created(derivation=broken), first)
        self.assertEqual(broken.calls, 0)

    def test_an_identical_request_replays_when_the_default_generation_moved(
            self):
        from unittest import mock

        first = self.created()
        newer = dict(execution_limits.GENERATIONS[
            execution_limits.CURRENT_GENERATION])
        newer["provider_turn"] = 7200
        at = max(execution_limits.GENERATIONS) + 1
        with mock.patch.dict(execution_limits.GENERATIONS, {at: newer}), \
                mock.patch.object(execution_limits, "CURRENT_GENERATION", at):
            self.assertEqual(self.created(), first)

    def test_every_caller_stated_member_still_refuses_when_it_changes(self):
        """THE CHANGED-INTENT CHECK IS NOT WEAKENED, member by member.

        J141: the template member changes the intent when it names ANOTHER template than the one the recorded
        creation resolved. Naming the very template a template-less creation resolved from the configured default is
        the repeat 07U requires of a creation recorded before it (an operator's creation names its template), and
        replays it -- `test_naming_the_resolved_default_replays_a_template_less_creation`."""
        from baton_v12.job_manager import role_contract
        first = self.created()
        for named in (
                {"task": {"task_id": TASK, "job_id": JOB,
                          "statement": "something else entirely"}},
                {"acceptance": ["a completely different requirement"]},
                {"scope": {"work": ["v12/python/tools/job_manager.py"],
                           "tests": list(TEST_SCOPE)}},
                {"scope": {"work": list(WORK_SCOPE), "tests": []}},
                {"template": role_contract.BASELINE_TEMPLATE},
                {"overrides": {"execution_limits": {
                    "provider_turn_seconds": 5400}}}):
            with self.subTest(named=sorted(named)):
                caught = self.refused(request=self.moved(**named))
                self.assertIn("DIFFERENT request", caught.message)
                self.assertEqual(self.rows()[0]["request_digest"],
                                 first["resolution"]["request_digest"]
                                 if "resolution" in first
                                 else self.rows()[0]["request_digest"])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual([row["stage_id"] for row in stage_rows(self.jobs)],
                         [f"{JOB}/implementation", f"{JOB}/review"])

    def test_naming_the_resolved_default_replays_a_template_less_creation(self):
        """J141 (owner 2026-12-19): A REQUEST RECORDED BEFORE 07U KEEPS ITS IDENTITY. A creation whose request named
        no template (it resolved the configured default) is repeated, now that an operator's creation must name one,
        naming that template: it replays the recorded creation exactly -- the identity is the digest of the request
        as recorded -- and performs nothing. Any other template is the changed intent and is refused."""
        from baton_v12.job_manager import role_contract
        first = self.created()
        self.assertEqual(first["template"]["origin"], "configured-default")
        self.assertEqual(self.created(request=self.moved(template=templates.DEFAULT_TEMPLATE)), first)
        self.assertEqual(self.created(request=self.moved(template=templates.DEFAULT_TEMPLATE)), first)
        caught = self.refused(request=self.moved(template=role_contract.BASELINE_TEMPLATE))
        self.assertIn("DIFFERENT request", caught.message)
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.created(), first)

    def test_a_request_naming_its_template_does_not_replay_a_template_less_one(self):
        """J141: the legacy repeat is one way only -- a creation that NAMED its template is not replayed by the
        same request without it (that request's identity never was the named one's)."""
        first = self.created(request=self.moved(template=templates.DEFAULT_TEMPLATE))
        self.assertEqual(first["template"]["origin"], "request")
        caught = self.refused(request=request())
        self.assertIn("DIFFERENT request", caught.message)

    def test_one_intent_spelled_two_ways_is_one_creation(self):
        """THE DIGEST IS OVER THE OWNED REQUEST, not the caller's bytes.

        A different member order is the same intent, which is
        `documents.owned_submission`'s own reason for normalizing.
        """
        first = self.created()
        reordered = {}
        for name in reversed(list(request())):
            reordered[name] = request()[name]
        self.assertEqual(list(reordered), list(reversed(list(request()))))
        self.assertEqual(self.created(request=reordered), first)

    def test_the_recorded_provenance_is_the_first_creations_derivation(self):
        """REPLAY DOES NOT REWRITE WHAT WAS CREATED.

        The answer and the row still describe the pool the Job was actually
        admitted against, which is the honest thing for them to say.
        """
        first = self.created()
        self.created(derivation=FakeDerivation(
            policy_digest="sha256:" + "5" * 64))
        self.assertEqual(self.rows()[0]["resolution_digest"],
                         first["resolution_digest"])
        self.assertEqual(resolution_of(self.jobs, JOB)["source"],
                         {"input_digest": INPUT, "policy_digest": POLICY})


class TheRequestedVerificationIsTheJobsOwn(CreationCase):
    """W321608 (reusable kickoff): a creation request MAY name the command the
    Job is verified by. It reaches the deployment's composition as part of
    the selection, it is inside the caller's intent, and a malformed one
    refuses before any effect."""

    OWN = ["python3", "-m", "unittest", "tests.job_manager.test_creation"]

    def test_it_reaches_the_selection_and_is_part_of_the_intent(self):
        held = self.created(request=request(verification=list(self.OWN)))
        self.assertEqual(self.derivation.selections[-1]["verification"],
                         self.OWN)
        self.assertEqual(self.created(request=request(
            verification=list(self.OWN))), held)
        plain = self.created(request=request(task={
            "task_id": "plain-task", "statement": STATEMENT}))
        self.assertNotIn("verification", self.derivation.selections[-1])
        digests = {row["job_id"]: row["request_digest"] for row in self.rows()}
        self.assertNotEqual(digests[held["job_id"]], digests[plain["job_id"]])
        # THE SAME TASK WITH ANOTHER VERIFICATION IS ANOTHER INTENT.
        with self.assertRaises(ContractRefusal):
            self.created(request=request(verification=["python3", "-V"]))

    def test_a_malformed_verification_refuses_before_any_effect(self):
        for bad in ([], "python3 -V", [""], ["python3", 3], None):
            with self.subTest(verification=bad):
                self.refused(request=request(verification=bad))
        self.refused(request=request(verification=["w"] * 65))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.derivation.calls, 0)


class CreateTimeWorkLabelsAreAppliedByTheActThatMakesTheWork(CreationCase):
    """W29401: `manager create --label`, at the operation.

    THE WHOLE RULE IN ONE SENTENCE: the labels a request states are applied by
    the act that CREATES the Work, and a creation that reuses an existing Work
    never relabels it. A shared derived Work is exactly what every Job of a
    deployment runs under, so a second creation that quietly added metadata to
    it would be mutating somebody else's Work with no `manage-work-labels`
    decision, no attributable actor and no event anybody authorized.
    """

    def recorded_digest(self, job_id=JOB):
        """The digest of the caller intent this store RESERVED.

        The reservation keeps the request's DIGEST and the three-member
        intent, not the request document -- so the labels are proved through
        the digest, which is exactly the thing a replay and a collision are
        decided by.
        """
        held, = [one for one in self.rows() if one["job_id"] == job_id]
        return held["request_digest"]

    def digest_of(self, **named):
        """The digest a request with these members would carry."""
        return digest(dict(request(**named)))

    def test_a_creation_that_states_no_labels_creates_the_work_unlabelled(self):
        """WHICH IS THE BEHAVIOUR OF EVERY CREATION BEFORE THIS OPTION, and
        the member is absent rather than empty."""
        self.authorization.known = False
        held = self.created()
        self.assertEqual(self.recorded_digest(), self.digest_of())
        self.assertEqual(self.authorization.created,
                         [(WORK_A,
                           creation.work_operation_id(JOB, WORK_A),
                           ())])
        self.assertEqual(held["work"]["requested_labels"], [])

    def test_one_and_repeated_labels_reach_the_creating_act(self):
        self.authorization.known = False
        held = self.created(request=request(labels=["v12"]))
        self.assertEqual(self.authorization.created[-1][2], ("v12",))
        self.assertEqual(held["work"]["requested_labels"], ["v12"])
        self.authorization = FakeAuthorization(known=False)
        several = self.created(
            authorization=self.authorization,
            request=request(labels=["v12", "release-foo", "hot"],
                            task={"task_id": "several",
                                  "statement": STATEMENT}))
        # SORTED AND NORMALIZED BY THE AUTHORITY'S OWN HELPER, so the operand
        # order the operator wrote is not a fact the Work records.
        self.assertEqual(self.authorization.created[-1][2],
                         ("hot", "release-foo", "v12"))
        self.assertEqual(several["work"]["requested_labels"],
                         ["hot", "release-foo", "v12"])

    def test_the_labels_are_normalized_into_the_requests_own_digest(self):
        """So two spellings of one key are ONE creation and not a collision
        about nothing."""
        self.authorization.known = False
        held = self.created(request=request(labels=["Release-Foo", "V12"]))
        # THE DIGEST IS THE NORMALIZED REQUEST'S, not the as-written one.
        self.assertEqual(self.recorded_digest(),
                         self.digest_of(labels=["release-foo", "v12"]))
        self.assertNotEqual(self.recorded_digest(),
                            self.digest_of(labels=["Release-Foo", "V12"]))
        self.assertEqual(self.authorization.created[-1][2],
                         ("release-foo", "v12"))
        # THE SAME INTENT, SPELLED ANOTHER WAY, REPLAYS.
        self.assertEqual(
            self.created(request=request(labels=["v12", "RELEASE-FOO"])),
            held)

    def test_two_operands_that_are_one_key_refuse_before_any_effect(self):
        self.authorization.known = False
        caught = self.refused(request=request(labels=["v12", "V12"]))
        self.assertIn("one label after normalization", caught.message)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.derivation.calls, 0)

    def test_a_malformed_or_oversized_label_set_refuses_before_any_effect(self):
        from baton_v12.authority.labels import MAX_LABELS

        for bad in ("team=core", ["v12,hot"], ["has space"], [""], [7],
                    "v12", None,
                    [f"label-{index:02d}" for index in range(MAX_LABELS + 1)]):
            with self.subTest(labels=bad):
                self.refused(request=request(labels=bad))
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.derivation.calls, 0)

    def test_the_labels_are_part_of_the_callers_intent(self):
        """A second request under one Job identity naming other labels is a
        DIFFERENT creation, and refuses rather than taking over the first."""
        self.authorization.known = False
        self.created(request=request(labels=["v12"]))
        caught = self.refused(request=request(labels=["v12", "hot"]))
        self.assertIn("already the creation of a DIFFERENT request",
                      caught.message)
        caught = self.refused(request=request())
        self.assertIn("already the creation of a DIFFERENT request",
                      caught.message)
        # AND THE RECORDED CREATION IS UNTOUCHED.
        self.assertEqual(self.recorded_digest(),
                         self.digest_of(labels=["v12"]))

    def test_an_exact_retry_replays_the_recorded_creation(self):
        self.authorization.known = False
        held = self.created(request=request(labels=["hot", "v12"]))
        again = self.created(request=request(labels=["v12", "hot"]))
        self.assertEqual(again, held)
        # ONE CREATING ACT, not two: the replay answers before the deployment
        # is asked anything at all.
        self.assertEqual(len(self.authorization.created), 1)

    def test_a_creation_that_reuses_a_work_refuses_to_relabel_it(self):
        """AND RESERVES NOTHING (W385292 review). No repair makes this
        creation the author of Work it did not make, so the Job identity is
        left for the request the guidance names: label the Work as its own
        act, then create without --label."""
        self.authorization = FakeAuthorization(labels=["v12"])
        caught = self.refused(authorization=self.authorization,
                              request=request(labels=["hot"]))
        self.assertIn("would reuse the existing Work", caught.message)
        self.assertIn("was not made by this creation", caught.message)
        self.assertIn("has no creation record this Authority attributes to "
                      "a creation", caught.message)
        self.assertIn("baton-v12-stack job label", caught.message)
        self.assertIn("Nothing was reserved by this request", caught.message)
        self.assertNotIn("is RESERVED", caught.message)
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.authorization.labels, ["v12"])
        self.assertEqual(self.rows(), [])
        # The accepted request remains immutable; changed intent has a new ID.
        held = self.created(authorization=self.authorization,
                            request=request(task={"task_id": "unlabelled", "statement": STATEMENT}))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], [])
        self.assertEqual(self.authorization.labels, ["v12"])

    def test_an_unlabelled_creation_still_reuses_an_existing_work(self):
        """THE PRESERVED BEHAVIOUR. A request that says nothing about labels
        reuses the Work exactly as it always did, whatever that Work carries.
        """
        self.authorization = FakeAuthorization(labels=["v12"])
        held = self.created(authorization=self.authorization)
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], [])
        self.assertEqual(self.authorization.labels, ["v12"])

    def test_a_work_already_carrying_the_asked_for_labels_still_refuses(self):
        """EQUAL OR SUBSET, STILL NOT THIS CREATION'S WORK (W385292 review).

        A matching set proves nothing about who made the Work. The first cut
        read "already carries every requested label" as "already in the
        asked-for state" and reused it, which admitted a labelled creation
        against Work another authorized act had labelled.
        """
        for carried, asked in ((["hot", "v12"], ["v12"]),
                               (["hot", "v12"], ["v12", "hot"]),
                               (["v12"], ["v12"])):
            with self.subTest(carried=carried, asked=asked):
                self.authorization = FakeAuthorization(labels=carried)
                caught = self.refused(authorization=self.authorization,
                                      request=request(labels=asked, task={"task_id": "labels-" + "-".join(asked), "statement": STATEMENT}))
                self.assertIn("was not made by this creation",
                              caught.message)
                self.assertIn("baton-v12-stack job label", caught.message)
                self.assertEqual(self.authorization.created, [])
                self.assertEqual(self.authorization.labels, carried)
                self.assertEqual(self.rows(), [])

    def test_a_work_another_creation_minted_refuses_even_with_equal_labels(
            self):
        """Two Jobs on one deployment share its derived Work. The second
        creation naming the labels the first one minted is a creation
        claiming labels it did not apply, and the record says whose act
        they were."""
        self.authorization.known = False
        first = self.created(request=request(labels=["v12"]))
        self.assertEqual(first["work"]["state"], "created")
        self.assertEqual(self.authorization.minted,
                         creation.work_operation_id(JOB, WORK_A))
        second = {"task_id": "second-job", "statement": STATEMENT}
        caught = self.refused(request=request(labels=["v12"], task=second))
        self.assertIn("was not made by this creation", caught.message)
        # AND THE RECORD IS NAMED WHOLE, not at the generic renderer's sixty.
        self.assertIn(f"was made by the operation "
                      f"`{creation.work_operation_id(JOB, WORK_A)}`",
                      caught.message)
        self.assertIn("Nothing was reserved by this request", caught.message)
        self.assertEqual(len(self.authorization.created), 1)
        self.assertEqual(len(self.rows()), 1)
        # WITHOUT LABELS THE SECOND JOB REUSES IT, as every creation has.
        held = self.created(request=request(task=dict(second, task_id="second-unlabelled", job_id=fixture_uuid("second-unlabelled"))))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], [])
        self.assertEqual(len(self.rows()), 2)

    def stopped_at_the_binding(self):
        """A deployment whose binding refuses, leaving a creation INCOMPLETE
        past the reservation and past the Work's minting."""
        return FakeBinding(refusal=ContractRefusal(
            "refused", "precondition", "the binding stopped this creation"))

    def test_an_incomplete_creation_that_minted_the_work_finishes_on_the_same_request(
            self):
        """THE PROVED EXCEPTION. The Work's creation record names this Job,
        so the Authority -- not a matching label set -- says this creation
        made it, and `_incomplete`'s promise holds: run the same request
        again and it finishes."""
        self.authorization.known = False
        self.refused(binding=self.stopped_at_the_binding(),
                     request=request(labels=["hot", "v12"]))
        self.assertEqual(
            self.authorization.created,
            [(WORK_A, creation.work_operation_id(JOB, WORK_A),
              ("hot", "v12"))])
        self.assertEqual(self.rows()[0]["state"], "intended")
        held = self.created(request=request(labels=["v12", "hot"]))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], ["hot", "v12"])
        # ONE MINTING ACT, and the Work carries what it was minted with.
        self.assertEqual(len(self.authorization.created), 1)
        self.assertEqual(self.authorization.labels, ["hot", "v12"])
        self.assertNotEqual(self.rows()[0]["state"], "intended")

    def test_the_minting_creation_naming_other_labels_is_a_different_creation(
            self):
        """The labels are in the reserved intent, so this is the existing
        changed-operands refusal of the journalled intent operation and not
        a relabelling question."""
        self.authorization.known = False
        self.refused(binding=self.stopped_at_the_binding(),
                     request=request(labels=["v12"]))
        caught = self.refused(request=request(labels=["hot"]))
        self.assertIn("DIFFERENT intent", caught.message)
        self.assertNotIn("job label", caught.message)
        self.assertEqual(self.authorization.labels, ["v12"])
        self.assertEqual(len(self.authorization.created), 1)

    def test_the_minting_creations_work_relabelled_since_refuses_by_name(
            self):
        """An authorized act changed this creation's own Work between the
        interrupted run and the repeat. The request is the same intent and
        the provenance is this creation's, so the refusal SAYS SO (W385292
        correction review R2): what was minted, what is carried now, the
        exact act that restores the minted set, and the reservation. It
        never calls this creation's own Work somebody else's and never tells
        a reserved identity to retry without --label -- the retry the
        reserved intent refuses as a collision."""
        self.authorization.known = False
        self.refused(binding=self.stopped_at_the_binding(),
                     request=request(labels=["v12"]))
        self.authorization.labels = ["hot", "v12"]
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                caught = self.refused(request=request(labels=["v12"]))
                self.assertIn("this creation minted the Work", caught.message)
                self.assertIn("carrying exactly 'v12'", caught.message)
                self.assertIn("it now carries 'hot', 'v12'", caught.message)
                self.assertIn(f"`baton-v12-stack job unlabel "
                              f"{WORK_A} --label hot` -- and run the same "
                              f"request again", caught.message)
                self.assertIn("new Job identity without --label",
                              caught.message)
                self.assertIn("is RESERVED", caught.message)
                self.assertIn("INCOMPLETE rather than undone", caught.message)
                self.assertNotIn("was not made by this creation",
                                 caught.message)
                self.assertNotIn("Nothing was reserved", caught.message)
                self.assertNotIn("repeat this creation without --label",
                                 caught.message)
                self.assertFalse(caught.durable)
        self.assertEqual(len(self.authorization.created), 1)
        self.assertEqual(self.authorization.labels, ["hot", "v12"])
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])
        # THE RETRY THE FIRST CORRECTION SUGGESTED COLLIDES: the reserved
        # intent names the labels, and that protection is untouched.
        caught = self.refused(request=request())
        self.assertIn("DIFFERENT intent", caught.message)
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])
        # FOLLOWING THE GUIDANCE FINISHES IT: the act it names, then the
        # same request -- `_incomplete`'s promise, kept.
        self.authorization.labels = ["v12"]
        held = self.created(request=request(labels=["v12"]))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], ["v12"])
        self.assertEqual(len(self.authorization.created), 1)
        self.assertNotEqual(self.rows()[0]["state"], "intended")

    def test_the_restoring_acts_name_exactly_what_is_missing_and_what_is_extra(
            self):
        """One `unlabel-work` for the labels the Work gained, THEN one
        `label-work` for the minted labels it lost -- removal first, because
        the Authority refuses an addition to a Work at its label capacity
        until a label is removed (W385292 correction review, full-capacity
        recovery) -- and only the ones needed."""
        self.authorization.known = False
        self.refused(binding=self.stopped_at_the_binding(),
                     request=request(labels=["v12"]))
        self.authorization.labels = ["hot"]
        caught = self.refused(request=request(labels=["v12"]))
        self.assertIn(f"`baton-v12-stack job unlabel {WORK_A} "
                      f"--label hot` and then `baton-v12-stack job "
                      f"label {WORK_A} --label v12` -- and run "
                      f"the same request again", caught.message)
        self.authorization.labels = []
        caught = self.refused(request=request(labels=["v12"]))
        self.assertIn("it now carries none", caught.message)
        self.assertIn(f"`baton-v12-stack job label {WORK_A} "
                      f"--label v12` -- and run the same request again",
                      caught.message)
        self.assertNotIn("unlabel", caught.message)
        self.authorization.labels = ["hot", "v12"]
        caught = self.refused(request=request(labels=["v12"]))
        self.assertIn(f"`baton-v12-stack job unlabel {WORK_A} "
                      f"--label hot` -- and run the same request again",
                      caught.message)
        self.assertNotIn("job label", caught.message)
        self.assertEqual(len(self.authorization.created), 1)

    def test_the_restoring_acts_at_full_capacity_remove_before_they_add(
            self):
        """A minted set of the full MAX_LABELS that lost one label and gained
        another still holds MAX_LABELS, so the one viable order is the
        removal first; the message names it so, and names every label in
        each act."""
        from baton_v12.authority.labels import MAX_LABELS

        minted = [f"label-{index:02}" for index in range(MAX_LABELS)]
        self.authorization.known = False
        self.refused(binding=self.stopped_at_the_binding(),
                     request=request(labels=minted))
        self.assertEqual(self.authorization.labels, minted)
        self.authorization.labels = sorted(minted[1:] + ["extra"])
        self.assertEqual(len(self.authorization.labels), MAX_LABELS)
        caught = self.refused(request=request(labels=minted))
        removing = (f"`baton-v12-stack job unlabel {WORK_A} "
                    f"--label extra`")
        adding = (f"`baton-v12-stack job label {WORK_A} "
                  f"--label label-00`")
        self.assertIn(f"{removing} and then {adding} -- and run the same "
                      f"request again, which finishes this creation",
                      caught.message)
        self.assertLess(caught.message.index(removing),
                        caught.message.index(adding))
        self.assertIn("is RESERVED", caught.message)
        self.assertFalse(caught.durable)
        self.assertEqual(len(self.authorization.created), 1)
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])
        # TWO LOST, TWO GAINED: each act names all of its labels, still in
        # the removal-first order.
        self.authorization.labels = sorted(minted[2:] + ["extra", "more"])
        caught = self.refused(request=request(labels=minted))
        self.assertIn(f"`baton-v12-stack job unlabel {WORK_A} "
                      f"--label extra --label more` and then "
                      f"`baton-v12-stack job label {WORK_A} "
                      f"--label label-00 --label label-01`", caught.message)
        # FOLLOWING THE NAMED ORDER FINISHES IT.
        self.authorization.labels = list(minted)
        held = self.created(request=request(labels=minted))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], minted)
        self.assertEqual(len(self.authorization.created), 1)
        self.assertNotEqual(self.rows()[0]["state"], "intended")

    def test_work_found_only_after_the_reservation_names_it_and_requires_a_new_identity(
            self):
        """THE INTERLEAVING (W385292 correction review R2): no Work at the
        pre-reservation check, somebody's Work by the authorization. The
        reservation exists and cannot complete, so the refusal says exactly
        that -- it never claims nothing was reserved -- names the Work's
        record, and requires a new Job identity. Repeated attempts say the
        same thing; the no-label retry collides as the refusal warns; and
        the guidance it gives actually works."""
        self.authorization = RacingAuthorization()
        first = self.refused(authorization=self.authorization,
                             request=request(labels=["v12"]))
        self.assertIn("appeared between this creation's check and its "
                      "authorization", first.message)
        self.assertIn("has no creation record this Authority attributes to "
                      "a creation", first.message)
        self.assertIn(f"The Job identity '{JOB}' is RESERVED for exactly "
                      f"this labelled request and that reservation CANNOT "
                      f"complete", first.message)
        self.assertIn("NEW Job identity without --label", first.message)
        self.assertIn("stays recorded and incomplete", first.message)
        self.assertNotIn("Nothing was reserved", first.message)
        self.assertNotIn("repeat this creation without --label",
                         first.message)
        self.assertNotIn("running the same request again finishes it",
                         first.message)
        self.assertTrue(first.durable)
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(self.authorization.labels, ["v12"])
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])
        for attempt in (2, 3):
            with self.subTest(attempt=attempt):
                again = self.refused(authorization=self.authorization,
                                     request=request(labels=["v12"]))
                self.assertEqual(again.message, first.message)
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])
        caught = self.refused(authorization=self.authorization,
                              request=request())
        self.assertIn("DIFFERENT intent", caught.message)
        second = {"task_id": "second-job", "statement": STATEMENT}
        held = self.created(authorization=self.authorization,
                            request=request(task=second))
        self.assertEqual(held["work"]["state"], "created")
        self.assertEqual(held["work"]["requested_labels"], [])
        self.assertEqual(self.authorization.created, [])
        self.assertEqual(len(self.rows()), 2)

    def test_work_another_creation_minted_in_between_is_named_by_its_record(
            self):
        other = creation.work_operation_id(fixture_uuid("job-other"), WORK_A)
        self.authorization = RacingAuthorization(minted=other)
        caught = self.refused(authorization=self.authorization,
                              request=request(labels=["v12"]))
        self.assertIn(f"was made by the operation `{other}`, not by this "
                      f"creation", caught.message)
        self.assertIn("is RESERVED for exactly this labelled request",
                      caught.message)
        self.assertNotIn("Nothing was reserved", caught.message)
        self.assertEqual([one["state"] for one in self.rows()], ["intended"])

    def test_the_minting_identity_is_bounded_and_distinct_across_the_job_id_domain(
            self):
        """R1 (W385292 correction review): a Job id is any durable text, an
        Authority operation id is the frozen opaque grammar at 160. The
        minting identity is the same 96 characters of that grammar for every
        Job id, deterministic, distinct per Job and per Work, and its
        spelling is stated so a reader holding the Job id can recompute it.
        """
        from baton_v12.authority import identity as grammar

        ids = [fixture_uuid("job-short"), "j" * 130, "j" * 160, "job-" + "x" * 400,
               "job/segment", "job with space", "job-\u00fc \U0001f680",
               "job:colon", "job\twith\ttabs"]
        minted = [creation.work_operation_id(one, WORK_A) for one in ids]
        for job_id, one in zip(ids, minted):
            with self.subTest(job_id=job_id[:24]):
                self.assertIsNone(grammar.opaque_id_fault(one))
                self.assertEqual(len(one), 96)
                self.assertTrue(one.startswith(
                    f"{creation.CREATE_KIND}.work:sha256:"))
                self.assertEqual(one, creation.work_operation_id(job_id,
                                                                  WORK_A))
        self.assertEqual(len(set(minted)), len(ids))
        self.assertNotEqual(creation.work_operation_id(JOB, WORK_A),
                            creation.work_operation_id(JOB, "0000000a-W2"))
        self.assertEqual(creation.work_operation_id(JOB, WORK_A),
                         f"{creation.CREATE_KIND}.work:"
                         + digest({"job_id": JOB, "work_id": WORK_A}))

    def test_uuid_jobs_with_long_or_non_opaque_names_mint_the_work(self):
        """Display names may be long or contain slashes; Work operation IDs
        still obey the Authority grammar and labelled retries mint once."""
        from baton_v12.authority import identity as grammar

        for job_id in ("j" * 130, "job/segment", "job-" + "x" * 300):
            for labels in ((), ("v12",)):
                with self.subTest(job_id=job_id[:16], labels=labels):
                    named = fixture_uuid(job_id + ("-labelled" if labels else ""))
                    task = {"task_id": job_id, "statement": STATEMENT,
                            "job_id": named}
                    asked = request(task=task, **({"labels": list(labels)}
                                                  if labels else {}))
                    authorization = FakeAuthorization(known=False)
                    bound_work = creation.generated_work_id(UUID, named)
                    binding = FakeBinding(bound=[named], work_id=bound_work)
                    held = self.created(authorization=authorization,
                                        binding=binding, request=asked)
                    self.assertEqual(held["work"]["state"], "created")
                    self.assertEqual(held["work"]["requested_labels"],
                                     list(labels))
                    (_, operation, applied), = authorization.created
                    self.assertEqual(operation,
                                     creation.work_operation_id(named,
                                                                bound_work))
                    self.assertIsNone(grammar.opaque_id_fault(operation))
                    self.assertEqual(applied, labels)
                    again = self.created(authorization=authorization,
                                         binding=binding, request=asked)
                    self.assertEqual(again, held)
                    self.assertEqual(len(authorization.created), 1)

    def test_a_closed_work_still_refuses_on_its_own_terms(self):
        """The order of the two refusals matters: a Job under a closed Work is
        refused for being unrunnable, not for the labels it asked for."""
        self.authorization = FakeAuthorization(state="closed")
        caught = self.refused(authorization=self.authorization,
                              request=request(labels=["v12"]))
        self.assertIn("ordinary Job is created under an OPEN Work",
                      caught.message)

    def test_the_resolver_is_never_handed_the_labels_member(self):
        """A Work label is metadata on the Work; nothing in a submission, a
        stage, a profile or the selector reads one, and the resolver's request
        contract is closed."""
        self.authorization.known = False
        self.created(request=request(labels=["v12"]))
        resolution = resolution_of(self.jobs, JOB)
        self.assertNotIn("labels", resolution)
        self.assertNotIn("labels", self.derivation.selections[-1])
        self.assertNotIn("labels", submission_of(self.jobs, f"sub-{JOB}"))


class TheCommandRequestsTheOperation(unittest.TestCase):
    """The CLI verb, and what it is NOT allowed to carry.

    SCH-1a: "The CLI requests the operation and reports its result." So the
    assertions here are about delegation and about an ARGUMENT LIST: a verb
    that offered `--input-digest` or `--profile-digest` would be asking an
    operator to configure the pool from a Job, which is the operator-authored
    manifest this milestone exists to remove.
    """

    def argv(self, *extra):
        return ["--store", "/i/jobs", "--incarnation", "jobs-1",
                "--authority-uuid", "0" * 31 + "a", "create",
                "--instance", "/i", "--control", "/i/control",
                "--authority", "/i/authority", "--task", TASK,
                "--statement", STATEMENT, "--acceptance", CRITERION,
                "--work-scope", WORK_SCOPE[0], *extra]

    def taken(self, *extra):
        """The parsed operands, without running anything."""
        import io
        from unittest import mock

        from tools import job_manager

        seen = {}

        def record(taken, clock, stream):
            seen["taken"] = taken
            seen["request"] = job_manager._creation_request(taken)
            return 0

        with mock.patch.object(job_manager, "_create", record):
            job_manager.main(self.argv(*extra), stream=io.StringIO())
        return seen

    def test_the_verb_offers_no_operand_for_a_derived_fact(self):
        import io
        from unittest import mock

        from tools import job_manager

        for forbidden in ("--input-digest", "--policy-digest", "--profile",
                          "--profile-name", "--profile-digest", "--work-id",
                          "--document", "--manifest", "--packet"):
            with self.subTest(forbidden=forbidden):
                with mock.patch.object(job_manager, "_create",
                                       lambda *a, **k: 0):
                    with self.assertRaises(SystemExit):
                        job_manager.main(self.argv(forbidden, "x"),
                                         stream=io.StringIO())

    def test_the_operator_words_become_the_resolvers_own_request(self):
        seen = self.taken("--test-scope", TEST_SCOPE[0])
        self.assertEqual(seen["request"], {
            "schema": templates.REQUEST_SCHEMA,
            "task": {"task_id": TASK, "statement": STATEMENT},
            "source_selection": creation.INSTALLED_SOURCE,
            "scope": {"work": list(WORK_SCOPE), "tests": list(TEST_SCOPE)},
            "acceptance": [CRITERION]})

    def test_an_absent_override_is_absent_rather_than_empty(self):
        """WHICH IS WHAT KEEPS AN UNCONFIGURED JOB A `/1` DOCUMENT."""
        self.assertNotIn("overrides", self.taken()["request"])
        held = self.taken("--provider-turn-seconds", "5400")["request"]
        self.assertEqual(held["overrides"],
                         {"execution_limits": {"provider_turn_seconds":
                                               5400}})
        both = self.taken("--provider-turn-seconds", "5400",
                          "--verification-command-seconds", "1200")
        self.assertEqual(both["request"]["overrides"]["execution_limits"],
                         {"provider_turn_seconds": 5400,
                          "verification_command_seconds": 1200})

    def test_a_verification_is_one_word_per_operand_and_absent_otherwise(self):
        """W321608: `--verification` carries one argument word per operand, in
        order, with the `=` form for a word that starts with a dash."""
        self.assertNotIn("verification", self.taken()["request"])
        held = self.taken("--verification", "python3", "--verification=-c",
                          "--verification", "raise SystemExit(0)")["request"]
        self.assertEqual(held["verification"],
                         ["python3", "-c", "raise SystemExit(0)"])

    def test_a_label_is_absent_unless_stated_and_repeatable_when_it_is(self):
        """W29401: `--label` is additive and states a Work fact.

        An absent member is "this creation says nothing about labels", which
        is what every creation before this option meant; the operands travel
        verbatim and the OPERATION normalizes them, so the one grammar is the
        authority's.
        """
        self.assertNotIn("labels", self.taken()["request"])
        held = self.taken("--label", "V12", "--label", "release-foo")
        self.assertEqual(held["request"]["labels"], ["V12", "release-foo"])

    def test_repeating_an_operand_accumulates_a_list(self):
        held = self.taken("--acceptance", "a second criterion",
                          "--work-scope", "v12/python/tools/job_manager.py",
                          "--test-scope", TEST_SCOPE[0])["request"]
        self.assertEqual(held["acceptance"],
                         [CRITERION, "a second criterion"])
        self.assertEqual(held["scope"]["work"],
                         [WORK_SCOPE[0], "v12/python/tools/job_manager.py"])

    def test_an_explicit_template_and_identities_travel(self):
        held = self.taken("--template", templates.IMPLEMENTATION_REVIEW,
                          "--job-id", fixture_uuid("job-chosen"),
                          "--submission-id", "sub-chosen")["request"]
        self.assertEqual(held["template"], templates.IMPLEMENTATION_REVIEW)
        self.assertEqual(held["task"]["job_id"], fixture_uuid("job-chosen"))
        self.assertEqual(held["task"]["submission_id"], "sub-chosen")

    def test_the_verb_delegates_every_decision_to_the_manager(self):
        """IT HOLDS NO RULE, asserted from the source.

        `_create` opens the control store read-only and `_created` composes
        four ports and calls one operation. A branch here deciding identity,
        uniqueness, servability or generation agreement would be the
        script-side precheck REC-7 forbids.

        W386365: the one exception policy `_create` holds is handing the
        request to a manager that is serving -- told by the guard owner's own
        type -- and the request path performs no creation either.
        """
        import ast
        import pathlib as _pathlib

        from tools import job_manager

        source = _pathlib.Path(job_manager.__file__).read_text(
            encoding="utf-8")
        nodes = {one.name: one for one in ast.parse(source).body
                 if type(one) is ast.FunctionDef}

        def calls(name):
            return {piece.func.attr if type(piece.func) is ast.Attribute
                    else getattr(piece.func, "id", None)
                    for piece in ast.walk(nodes[name])
                    if type(piece) is ast.Call}

        self.assertIn("_performed", calls("_create"))
        self.assertIn("_created", calls("_performed"))
        self.assertIn("create_template_job", calls("_created"))
        # W386365 R1: THE INTENT IS RECORDED BEFORE THE OPERATION IS ASKED.
        line = {}
        for piece in ast.walk(nodes["_create"]):
            if type(piece) is ast.Call:
                named = piece.func.attr if type(piece.func) is ast.Attribute else getattr(piece.func, "id", None)
                line.setdefault(named, piece.lineno)
        self.assertLess(line["record"], line["_performed"])
        self.assertIn("open_readonly", calls("_create"),
                      "the control store is opened read-only")
        self.assertNotIn("create_template_job", calls("_requested"),
                         "a request is recorded, never performed, by the "
                         "command")
        for name in ("_create", "_created", "_requested"):
            self.assertNotIn("submit", calls(name))
            self.assertNotIn("resolve", calls(name),
                             "the CLI does not resolve; the manager does")
        handled = [piece for piece in ast.walk(nodes["_create"])
                   if type(piece) is ast.ExceptHandler]
        self.assertEqual([ast.unparse(one.type) for one in handled],
                         ["workspaces.ManagerActive"],
                         "_create's one exception policy is the serving "
                         "manager")
        for piece in ast.walk(nodes["_created"]):
            self.assertNotIsInstance(piece, ast.ExceptHandler,
                                     "_created holds no exception policy")


class ARequestRecordedForTheServingManager(CreationCase):
    """W386365: `creation_requests`, the durable request a command records
    when the instance's manager is serving, asked of the real Job store."""

    PLACE = {"instance": "/srv/instance", "authority": "/srv/instance/db/authority.sqlite3", "route": None}

    def setUp(self):
        super().setUp()
        from baton_v12.job_manager import creation_requests
        self.requests = creation_requests

    def test_a_request_is_recorded_once_and_found_again(self):
        first = self.requests.record(self.jobs, request(), self.PLACE)
        again = self.requests.record(self.jobs, request(), self.PLACE)
        self.assertEqual(first, again)
        self.assertEqual(first["state"], "pending")
        self.assertEqual(first["attempts"], 1)
        # ITS IDENTITY IS THE CREATION'S OWN: the Job and the request digest
        # `create_template_job` would journal under.
        intent = creation.intent_of(request())
        self.assertEqual((first["job_id"], first["request_digest"]), (intent["job_id"], intent["request_digest"]))
        self.assertEqual(first["request_id"], self.requests.request_id(intent["job_id"], intent["request_digest"]))
        held = self.requests.pending(self.jobs)
        self.assertEqual([one["request_id"] for one in held], [first["request_id"]])
        # AND WHAT THE MANAGER IS HANDED IS A REQUEST THE CREATION ACCEPTS AS
        # THE SAME INTENT, with the place the operator named.
        self.assertEqual(creation.intent_of(held[0]["request"])["request_digest"], intent["request_digest"])
        self.assertEqual(held[0]["place"], self.PLACE)
        # NOTHING WAS CREATED BY RECORDING.
        self.assertEqual(creation.created_job_rows(self.jobs), [])
        self.assertEqual(creation.recorded_creation(self.jobs, request()), (False, None))

    def test_a_different_intent_under_the_same_job_is_refused_and_not_recorded(self):
        first = self.requests.record(self.jobs, request(), self.PLACE)
        changed = request(task={"task_id": TASK, "statement": "Another statement entirely."})
        with self.assertRaises(ContractRefusal) as caught:
            self.requests.record(self.jobs, changed, self.PLACE)
        self.assertIn("DIFFERENT intent", caught.exception.message)
        self.assertEqual(self.requests.status(self.jobs, first["job_id"]), first)

    def test_an_answer_is_recorded_once_per_attempt(self):
        first = self.requests.record(self.jobs, request(), self.PLACE)
        self.requests.settle(self.jobs, first, "created", {"job_id": first["job_id"]})
        held = self.requests.status(self.jobs, first["job_id"])
        self.assertEqual((held["state"], held["answer"]), ("created", {"job_id": first["job_id"]}))
        self.assertEqual(self.requests.pending(self.jobs), [])
        self.assertFalse(self.requests.has_pending(self.jobs))
        # THE SAME ANSWER AGAIN IS THE SAME ACT; a created request asked
        # again stays created and is not queued a second time.
        self.requests.settle(self.jobs, first, "created", {"job_id": first["job_id"]})
        self.assertEqual(self.requests.record(self.jobs, request(), self.PLACE), held)
        for state, answer in (("pending", {"a": 1}), ("created", {}), ("done", {"a": 1})):
            with self.subTest(state=state):
                with self.assertRaises(ContractRefusal):
                    self.requests.settle(self.jobs, first, state, answer)

    def test_a_refused_request_asked_again_is_queued_again(self):
        first = self.requests.record(self.jobs, request(), self.PLACE)
        refusal = {"category": "refused", "code": "precondition", "message": "no lane"}
        self.requests.settle(self.jobs, first, "refused", refusal)
        self.assertEqual(self.requests.status(self.jobs, first["job_id"])["answer"], refusal)
        elsewhere = dict(self.PLACE, route="impl")
        with self.assertRaises(ContractRefusal):
            self.requests.record(self.jobs, request(), elsewhere)
        second = self.requests.record(self.jobs, request(), self.PLACE)
        self.assertEqual((second["request_id"], second["state"], second["attempts"], second["answer"]),
                         (first["request_id"], "pending", 2, None))
        # Repair the prerequisite, then retry the original operands.
        self.assertEqual(self.requests.pending(self.jobs)[0]["place"], self.PLACE)
        # AND THE FIRST ATTEMPT'S ANSWER CANNOT BE WRITTEN OVER THE SECOND.
        with self.assertRaises(ContractRefusal):
            self.requests.settle(self.jobs, dict(first, attempts=3), "created", {"job_id": first["job_id"]})
        self.requests.settle(self.jobs, second, "created", {"job_id": first["job_id"]})
        self.assertEqual(self.requests.status(self.jobs, first["job_id"])["state"], "created")

    def test_a_finished_creation_supersedes_a_concurrent_refusal_of_the_same_attempt(self):
        """Two performers of one request: the loser is refused as
        concurrent, then the winner finishes. The Job is the outcome."""
        first = self.requests.record(self.jobs, request(), self.PLACE)
        self.requests.settle(self.jobs, first, "refused", {"category": "refused", "code": "precondition",
                                                           "message": "another creation is in flight"})
        self.requests.settle(self.jobs, first, "created", {"job_id": first["job_id"]})
        held = self.requests.status(self.jobs, first["job_id"])
        self.assertEqual((held["state"], held["attempts"], held["answer"]), ("created", 1, {"job_id": first["job_id"]}))
        # AND NOTHING REPLACES CREATED: the same refusal again is the act
        # already recorded, and leaves the request created.
        self.requests.settle(self.jobs, first, "refused", {"category": "refused", "code": "precondition",
                                                           "message": "another creation is in flight"})
        self.assertEqual(self.requests.status(self.jobs, first["job_id"])["state"], "created")
        with self.assertRaises(ContractRefusal):
            self.requests.settle(self.jobs, dict(first, attempts=2), "refused",
                                 {"category": "refused", "code": "precondition", "message": "no such attempt"})

    def test_a_request_under_an_identity_a_creation_already_holds_is_checked_against_it(self):
        """Direct creation and queued requests share durable acceptance."""
        self.created()
        with self.assertRaises(ContractRefusal) as caught:
            self.requests.record(self.jobs, request(task={"task_id": TASK, "statement": "Changed."}), self.PLACE)
        self.assertIn("DIFFERENT intent", caught.exception.message)
        self.assertEqual(self.requests.status(self.jobs, JOB)["state"], "created")
        # The same intent replays its completed acceptance.
        held = self.requests.record(self.jobs, request(), {"instance": self.stand_in["root"], "authority": self.stand_in["authority_store"]})
        self.assertEqual(held["state"], "created")
        self.assertTrue(creation.recorded_creation(self.jobs, request())[0])

    def test_a_refused_request_retains_its_original_uuid_operands(self):
        refusal = {"category": "refused", "code": "precondition", "message": "no lane"}
        first = self.requests.record(self.jobs, request(), self.PLACE)
        self.requests.settle(self.jobs, first, "refused", refusal)
        before = self.requests.status(self.jobs, first["job_id"])
        changed = request(task={"task_id": TASK, "statement": "Changed."})
        with self.assertRaises(ContractRefusal):
            self.requests.record(self.jobs, changed, self.PLACE)
        self.assertEqual(self.requests.status(self.jobs, first["job_id"]), before)
        second = self.requests.record(self.jobs, request(), self.PLACE)
        self.assertEqual((second["request_id"], second["attempts"]), (first["request_id"], 2))

    def test_waiter_reports_its_original_refusal_after_exact_requeue(self):
        first = self.requests.record(self.jobs, request(), self.PLACE)
        refusal = {"category": "refused", "code": "precondition", "message": "first route unavailable"}
        self.requests.settle(self.jobs, first, "refused", refusal)
        self.requests.record(self.jobs, request(), self.PLACE)
        with self.assertRaisesRegex(ContractRefusal, "first route unavailable"):
            self.requests.attempt_status(self.jobs, first["job_id"], first["request_id"], first["attempts"])

    def test_every_ordinary_job_names_its_own_work(self):
        one = creation.generated_work_id("0000000a" + "0" * 24, fixture_uuid("job-one"))
        self.assertEqual(one, creation.generated_work_id("0000000a" + "0" * 24, fixture_uuid("job-one")))
        self.assertTrue(one.startswith("0000000a-W"))
        self.assertNotEqual(one, creation.generated_work_id("0000000a" + "0" * 24, fixture_uuid("job-two")))
        self.assertNotEqual(one, creation.generated_work_id("0000000b" + "0" * 24, fixture_uuid("job-one")))
        for bad in ("", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ContractRefusal):
                    creation.generated_work_id("0000000a" + "0" * 24, bad)


# Import the module, not its TestCase classes: one registry owns each case.
from tests.tools import test_connected_creation as connected_creation

from tests.job_manager.fixtures import admitted_submit as submit


class OrdinaryUUID(connected_creation.ConnectedCreationCase):
    """Real CLI, Authority, durable stores, ownership locks and binding writer.

    Only the installed runtime bytes are a deterministic fixture. No provider,
    engine or execution is simulated as having run. Boundary counters below
    count actual calls and durable rows independently.
    """

    def setUp(self):
        import os
        from unittest import mock
        from tools import creation_ports
        from tests.manager import disk_roots
        patcher = mock.patch.dict(os.environ, {"BATON_V12_STACK_TEST_ROOT": disk_roots.disk_backed_root()})
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.installed()
        store, _ = self.rows()
        store.close()
        self.boundaries = []
        for owner, method, label in (
                (creation_ports.ProjectAdmission, "bind", "authorization"),
                (creation_ports.NewJobBinding, "_publish_install", "binding-publication"),
                (creation.submission, "submit", "submission"),
                (templates, "submission_for_admission", "admission")):
            original = getattr(owner, method)
            def counted(*args, _original=original, _label=label, **kwargs):
                self.boundaries.append(_label)
                return _original(*args, **kwargs)
            patcher = mock.patch.object(owner, method, counted)
            patcher.start()
            self.addCleanup(patcher.stop)

    def operands(self, path, *, name="same display name", job_id=None, incarnation="uuid-first", statement="An ordinary UUID Job."):
        argv = connected_creation.ConnectedCreationCase.argv(self, task=name, statement=statement)
        # These cases intentionally exercise automatic production generation,
        # independently of the stable explicit IDs in older regression fixtures.
        for flag in ("--job-id", "--request-file"):
            if flag in argv:
                at = argv.index(flag)
                del argv[at:at + 2]
        argv[argv.index("--incarnation") + 1] = incarnation
        argv += ["--request-file", str(path)]
        if job_id is not None:
            argv += ["--job-id", job_id]
        return argv

    def run_create(self, argv):
        import io
        from tools import job_manager
        out = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=out), 0)
        return json.loads(out.getvalue())

    def retained(self, path):
        from pathlib import Path
        return json.loads(Path(path).read_text())

    def counts(self):
        import sqlite3
        result = {}
        for database, tables in (("job_store", ("template_jobs", "jobs", "submissions", "stages")),
                                 ("authority_store", ("work", "work_creation", "authorization_decision"))):
            with sqlite3.connect(self.owned[database]) as connection:
                for table in tables:
                    result[table] = connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        from tools.creation_ports import NewJobBinding
        from tools import bootstrap
        result["bindings"] = len(bootstrap.jobs_of(NewJobBinding(self.state)._install()))
        result["external_calls"] = {key: self.boundaries.count(key) for key in
                                    ("authorization", "binding-publication", "submission", "admission")}
        return result

    def evidence(self, **values):
        print("UUID evidence " + self._testMethodName + " " + json.dumps(values, sort_keys=True))

    def test_client_retains_uuid_and_validates_name(self):
        from pathlib import Path
        from unittest import mock
        from tools import job_manager
        path = Path(self.root) / "client.json"
        argv = self.operands(path)
        before = self.counts()
        # Fail at the first server-side lookup: the client file must already
        # contain every operand, including the UUID, before any dispatch.
        def lost(*args):
            self.assertEqual(self.retained(path)["request"]["task"]["task_id"], "same display name")
            raise ConnectionError("lost before first server response")
        with mock.patch.object(job_manager, "_instance_of", lost):
            with self.assertRaises(ConnectionError):
                self.run_create(argv)
        retained = self.retained(path)
        named = retained["request"]["task"]["job_id"]
        self.assertEqual(uuid.UUID(named).version, 4)
        self.assertEqual(str(uuid.UUID(named)), named)
        self.assertEqual(self.counts(), before)
        # Python's uuid4 uses os.urandom; force its input at the client boundary.
        from tools.creation_ports import retain_request
        raw = request()
        raw["task"].pop("job_id")
        with mock.patch("os.urandom", return_value=bytes(range(16))) as entropy:
            generated, _ = retain_request(raw, path=Path(self.root) / "entropy.json")
        entropy.assert_called_once_with(16)
        self.assertEqual(generated["task"]["job_id"], str(uuid.UUID(bytes=bytes(range(16)), version=4)))
        for bad in ("", " \t\n"):
            with self.subTest(name=bad), self.assertRaises(ContractRefusal):
                self.run_create(self.operands(Path(self.root) / "invalid-name.json", name=bad))
        missing = dict(retained["request"], task={"statement": STATEMENT, "job_id": named})
        with self.assertRaises(ContractRefusal):
            creation.intent_of(missing)
        for bad in (None, "not-a-uuid", str(uuid.UUID(int=0)), str(uuid.uuid5(uuid.NAMESPACE_DNS, "name")), named.upper()):
            invalid = json.loads(json.dumps(retained["request"]))
            invalid["task"]["job_id"] = bad
            with self.subTest(job_id=bad):
                with self.assertRaises(ContractRefusal):
                    creation.intent_of(invalid)
                if type(bad) is str:
                    with self.assertRaises(ContractRefusal):
                        self.run_create(self.operands(Path(self.root) / "invalid-id.json", job_id=bad))
        self.assertEqual(self.counts(), before)
        answer = self.run_create(argv)
        self.assertEqual(answer["job_id"], named)
        self.assertEqual(self.retained(path), retained)
        self.evidence(before=before, after=self.counts(), retained=retained, receipt=answer)

    def test_duplicate_names(self):
        from pathlib import Path
        before = self.counts()
        a = self.run_create(self.operands(Path(self.root) / "a.json"))
        b = self.run_create(self.operands(Path(self.root) / "b.json"))
        self.assertNotEqual(a["job_id"], b["job_id"])
        self.assertNotEqual(a["work_id"], b["work_id"])
        self.assertEqual(a["display_name"], b["display_name"])
        store, _ = self.rows()
        from baton_v12.job_manager.submission import job_of
        with self.assertRaises(ContractRefusal):
            job_of(store, a["display_name"])
        for answer in (a, b):
            self.assertEqual(job_of(store, answer["job_id"])["job_id"], answer["job_id"])
            self.assertEqual(self.bindings()[answer["job_id"]]["job_work_id"], answer["work_id"])
        after = self.counts()
        for key in ("jobs", "template_jobs", "work", "work_creation", "submissions", "bindings"):
            self.assertEqual(after[key] - before[key], 2, key)
        self.assertEqual(after["external_calls"], dict.fromkeys(after["external_calls"], 2))
        self.evidence(before=before, after=after, receipts=[a, b])

    def test_concurrent_exact_retry(self):
        from pathlib import Path
        from unittest import mock
        from tools import job_manager
        path = Path(self.root) / "race.json"
        argv = self.operands(path)
        before = self.counts()
        entered, release = threading.Event(), threading.Event()
        original = creation._acquired
        def pause(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(15):
                raise AssertionError("concurrent request never reached the barrier")
            return result
        answers, errors = [], []
        def first():
            try:
                answers.append(self.run_create(argv))
            except BaseException as error:
                errors.append(error)
        with mock.patch.object(creation, "_acquired", pause):
            thread = threading.Thread(target=first)
            thread.start()
            try:
                self.assertTrue(entered.wait(15))
                # Same durable operands while the first owner is paused.
                with self.assertRaises(ContractRefusal):
                    self.run_create(argv)
            finally:
                release.set()
                thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(answers), 1)
        after = self.counts()
        self.assertEqual(self.run_create(argv), answers[0])
        self.assertEqual(self.counts(), after)
        for key in ("jobs", "template_jobs", "work", "work_creation", "submissions", "bindings"):
            self.assertEqual(after[key] - before[key], 1, key)
        self.assertEqual(after["external_calls"], dict.fromkeys(after["external_calls"], 1))
        self.evidence(before=before, after=after, receipt=answers[0])

    def test_restart_after_reservation(self):
        from pathlib import Path
        from unittest import mock
        path = Path(self.root) / "restart.json"
        before = self.counts()
        import subprocess
        import sys
        root = str(Path(__file__).resolve().parents[2])
        script = """import os, sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/src']
from tools import job_manager, creation_ports
from baton_v12.job_manager import creation, submission, templates
def forbidden(*args, **kwargs):
    raise AssertionError('interrupted creation crossed an external boundary')
creation_ports.ProjectAdmission.bind = forbidden
creation_ports.NewJobBinding._publish_install = forbidden
submission.submit = forbidden
templates.submission_for_admission = forbidden
original = creation._acquired
def interrupt(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(79)  # Reservation and acquisition committed; no Python cleanup.
creation._acquired = interrupt
raise SystemExit(job_manager.main(sys.argv[2:]))
"""
        done = subprocess.run([sys.executable, "-B", "-I", "-c", script, root, *self.operands(path)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 79, done.stderr)
        reserved = self.counts()
        self.assertEqual(reserved["template_jobs"], before["template_jobs"] + 1)
        for key in before.keys() - {"template_jobs"}:
            self.assertEqual(reserved[key], before[key], key)
        # The kernel released the dead process's locks. Reopen durable state
        # through the CLI with a different manager incarnation.
        answer = self.run_create(self.operands(path, incarnation="uuid-restarted"))
        self.assertEqual(answer["job_id"], self.retained(path)["request"]["task"]["job_id"])
        after = self.counts()
        self.assertEqual(self.run_create(self.operands(path, incarnation="uuid-third")), answer)
        self.assertEqual(self.counts(), after)
        for key in ("jobs", "template_jobs", "work", "work_creation", "submissions", "bindings"):
            self.assertEqual(after[key] - before[key], 1, key)
        self.assertEqual(after["external_calls"], dict.fromkeys(after["external_calls"], 1))
        self.evidence(before=before, reserved=reserved, after=after, receipt=answer)

    def test_lost_reply_restart(self):
        from pathlib import Path
        from unittest import mock
        from tools import job_manager
        path = Path(self.root) / "lost.json"
        before = self.counts()
        # The client receives no successful reply. Recover the expected
        # receipt independently from the committed manager journal below.
        with mock.patch.object(job_manager, "_emit", side_effect=ConnectionError("reply lost")):
            with self.assertRaises(ConnectionError):
                self.run_create(self.operands(path))
        retained = self.retained(path)
        store, _ = self.rows()
        found, original = creation.recorded_creation(store, retained["request"])
        self.assertTrue(found)
        store.close()
        after = self.counts()
        # A genuinely fresh process: no inherited manager, port cache or
        # remembered result. Any attempted external boundary is a failure.
        import subprocess
        import sys
        root = str(Path(__file__).resolve().parents[2])
        script = """import sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + '/src']
from tools import job_manager, creation_ports
from baton_v12.job_manager import submission, templates
def forbidden(*args, **kwargs):
    raise AssertionError('completed replay crossed an external creation boundary')
creation_ports.ProjectAdmission.bind = forbidden
creation_ports.NewJobBinding._publish_install = forbidden
submission.submit = forbidden
templates.submission_for_admission = forbidden
raise SystemExit(job_manager.main(sys.argv[2:]))
"""
        done = subprocess.run([sys.executable, "-B", "-I", "-c", script, root,
                               *self.operands(path, incarnation="uuid-after-loss")],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        replay = json.loads(done.stdout)
        self.assertEqual(replay, original)
        self.assertEqual(self.retained(path), retained)
        self.assertEqual(self.counts(), after)
        self.assertEqual(after["external_calls"], dict.fromkeys(after["external_calls"], 1))
        self.evidence(before=before, after=after, original=original, replay=replay)

    def test_conflicting_uuid_has_no_effects(self):
        from pathlib import Path
        path = Path(self.root) / "original.json"
        original = self.run_create(self.operands(path))
        retained = self.retained(path)
        before = self.counts()
        # Bypass client retention to prove the manager, independently, refuses.
        store, _ = self.rows()
        from baton_v12.job_manager import creation_requests
        for field, value in (("task_id", "changed name"), ("statement", "changed substantive intent")):
            changed = json.loads(json.dumps(retained["request"]))
            changed["task"][field] = value
            with self.subTest(field=field):
                with self.assertRaisesRegex(ContractRefusal, "DIFFERENT request"):
                    creation.recorded_creation(store, changed)
                with self.assertRaises(ContractRefusal):
                    creation_requests.record(store, changed, retained["place"])
                kwargs = {"name" if field == "task_id" else "statement": value}
                with self.assertRaisesRegex(ContractRefusal, "DIFFERENT request"):
                    self.run_create(self.operands(Path(self.root) / (field + ".json"),
                                                  job_id=original["job_id"], **kwargs))
                self.assertEqual(self.counts(), before)
                self.assertEqual(creation.recorded_creation(store, retained["request"]), (True, original))
        store.close()
        route_argv = self.operands(Path(self.root) / "changed-route.json", job_id=original["job_id"])
        with self.assertRaisesRegex(ContractRefusal, "DIFFERENT request"):
            self.run_create(route_argv + ["--route", "baton.impl"])
        with self.assertRaises(ContractRefusal):
            self.run_create(self.operands(path, name="changed name"))
        self.assertEqual(self.run_create(self.operands(path, incarnation="uuid-conflict-restart")), original)
        self.assertEqual(self.counts(), before)
        self.evidence(before=before, after=self.counts(), receipt=original)


if __name__ == "__main__":
    unittest.main()


class ProfileAwareCreation(CreationCase):
    def test_direct_and_queued_operands_keep_exact_profile_after_defaults_move(self):
        from baton_v12.job_manager import creation_requests
        from tests.verification_profiles import registry
        configured = registry()
        from tests.job_manager.project_fixture import PROJECT
        configured['project'] = PROJECT
        self.derivation.answer['verification_profiles'] = configured
        wanted = request(schema='baton.v12.project-job-request/2', verification_profile={'name': 'baton-python'})
        # The ordinary queue validates/preserves the same creation operands.
        queued = creation_requests.record(self.jobs, wanted, {"instance": self.stand_in["root"], "authority": self.stand_in["authority_store"]})
        first = self.created(request=wanted)
        self.assertEqual(first['verification_profile']['origin'], 'job')
        configured['project_default'] = None
        configured['revision'] = 'changed'
        self.assertEqual(self.created(request=wanted), first)
        self.assertEqual(creation.resolution_of(self.jobs, first['job_id'])['verification_profile'], first['verification_profile'])
        self.assertIsNotNone(queued)
