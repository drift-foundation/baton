"""W385263 / M386422: the owner's integration receipt for an ordinary Job; W386746: the owner's decline.

The receipt is journalled in the real Job store and read back by the real
status projection with NO control store (`Unobserved`), which is exactly the
services-stopped read. The accepted-candidate precondition is the product's
own (`review_verdicts.matching` over a real review line, covered in
`test_review_verdicts`); here it is stood in by name so every refusal,
the idempotent retry and the collision can be driven directly. The target
commit is read from a real disposable Git repository.
"""
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, job_integration, status, submit
from baton_v12.job_manager.delegation import Unobserved
from tools import job_observation

from tests.job_manager.fixtures import admitted_submit as submit

if __package__:
    from .fixtures import NOW, UUID, JobManagerCase, submission
else:
    from fixtures import NOW, UUID, JobManagerCase, submission

# M386415, the field case: accepted candidate 340f8674 integrated on main as 6540775d, one tree.
HEAD = "340f867479024e6dcffec92345a2dfc5d0263189"
TREE = "35686824a2f560f9c20e80d6905873dd0c89c41e"
ACTOR = {"participant": "baton.slaw", "principal": "principal:baton.slaw"}


def verdict(**changed):
    held = {"disposition": "accepted", "verdict_id": "verdict-a", "attachment_id": "review-a",
            "attempt_id": "attempt-review", "checkpoint_id": "checkpoint-a", "line_id": "line-a",
            "base_object": "6ac23589f24aa94fe8cfd9cb7d79eb57d78d061c", "head_object": HEAD,
            "tree_object": TREE, "importable": True}
    held.update(changed)
    return held


PHASES = [{"stage_id": "job-a/implementation", "state": "completed", "attempt_id": "attempt-impl"},
          {"stage_id": "job-a/review", "state": "completed", "attempt_id": "attempt-review"}]


class ExactTreeTestAdapter:
    """Deterministic trusted capability for journal-only tests, not user proof."""
    name = "test-exact-tree/1"

    def prove(self, accepted, target):
        if target["tree"] != accepted["tree_object"]:
            raise ContractRefusal("refused", "precondition", "exact-tree integrations only")
        return {"adapter": self.name, "verdict_id": accepted["verdict_id"],
                "candidate": accepted["head_object"], "target": target, "evidence": "simulation"}


class TheOwnerRecordsTheIntegrationOfItsAcceptedCandidate(JobManagerCase):
    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)
        submit(self.jobs, submission())

    def record(self, candidate=HEAD, commit="6540775d5f29bea86f71756486c092be9d0a3ccd", tree=TREE, accepted=None):
        with mock.patch.object(job_integration, "accepted_candidate",
                               return_value=(PHASES, accepted if accepted is not None else verdict())):
            return job_integration.record(self.jobs, "job-a", candidate=candidate, target={"commit": commit, "tree": tree},
                                          actor=ACTOR, operations=Unobserved(), control=None, adapter=ExactTreeTestAdapter())

    def journal(self):
        return self.jobs._connection.execute("SELECT count(*) FROM operations WHERE kind=?",
                                             (job_integration.KIND,)).fetchone()[0]

    def test_unfinished_phases_are_refused_by_the_real_precondition_and_record_nothing(self):
        with self.assertRaises(ContractRefusal) as refused:
            job_integration.record(self.jobs, "job-a", candidate=HEAD, target={"commit": "6540775d5f29bea86f71756486c092be9d0a3ccd", "tree": TREE},
                                   actor=ACTOR, operations=Unobserved(), control=None, adapter=ExactTreeTestAdapter())
        self.assertIn("have not finished", str(refused.exception))
        with self.assertRaises(ContractRefusal) as unknown:
            job_integration.record(self.jobs, "job-z", candidate=HEAD, target={"commit": "6540775d5f29bea86f71756486c092be9d0a3ccd", "tree": TREE},
                                   actor=ACTOR, operations=Unobserved(), control=None, adapter=ExactTreeTestAdapter())
        self.assertIn("no ordinary Job job-z", str(unknown.exception))
        self.assertEqual(self.journal(), 0)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_the_receipt_persists_and_an_IDENTICAL_retry_returns_it_unchanged(self):
        first = self.record()
        self.assertEqual(first["candidate"]["head_object"], HEAD)
        self.assertEqual(first["target"], {"commit": "6540775d5f29bea86f71756486c092be9d0a3ccd", "tree": TREE})
        self.assertEqual(first["recorded_by"], ACTOR)
        self.assertEqual(first["phases"], PHASES)
        self.instants.append("2026-11-26T19:00:00.000Z")
        self.assertEqual(self.record(), first)
        self.assertEqual(self.journal(), 1)
        self.assertEqual(job_integration.receipt_of(self.jobs, "job-a"), first)

    def test_a_CONFLICTING_receipt_and_a_MISMATCHED_candidate_are_refused(self):
        first = self.record()
        for label, call in (("another commit", lambda: self.record(commit="1" * 40)),
                            ("another candidate", lambda: self.record(candidate="2" * 40))):
            with self.subTest(label), self.assertRaises(ContractRefusal) as refused:
                call()
            self.assertIn("already has an integration receipt", str(refused.exception))
        self.assertEqual(job_integration.receipt_of(self.jobs, "job-a"), first)
        self.assertEqual(self.journal(), 1)

    def test_a_candidate_that_is_not_the_accepted_one_or_a_foreign_tree_records_nothing(self):
        cases = (("not the accepted head", dict(candidate="3" * 40), "is not Job job-a's accepted candidate"),
                 ("another tree", dict(tree="4" * 40), "exact-tree integrations only"))
        for label, changed, words in cases:
            with self.subTest(label), self.assertRaises(ContractRefusal) as refused:
                self.record(**changed)
            self.assertIn(words, str(refused.exception))
        self.assertEqual(self.journal(), 0)

    def test_DONE_is_read_from_the_receipt_with_every_service_stopped(self):
        before = status(self.jobs, Unobserved(), observed_at=NOW)
        self.assertNotIn("integration", before["jobs"][0])
        receipt = self.record()
        document = status(self.jobs, Unobserved(), observed_at=NOW)
        job = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        self.assertEqual(job["integration"], receipt)
        self.assertNotIn("integration", next(one for one in document["jobs"] if one["job_id"] == "job-b"))
        view = job_observation.job_view(document, job)
        self.assertEqual(view["headline"], "DONE")
        self.assertIn("Integrated as 6540775d5f29bea86f71756486c092be9d0a3ccd from accepted candidate " + HEAD, view["headline_reason"])
        self.assertEqual(view["integration"], receipt)


REASON = "W386632 field-test probe; not imported (field-run-m386714/RESULT.md)"
COMMIT = "6540775d5f29bea86f71756486c092be9d0a3ccd"


def frozen(*stages):
    """Frozen stage records (084C2): (key, kind, depends_on keys) each."""
    return tuple({"key": key, "name": key, "role": key, "kind": kind, "depends_on": tuple(after), "workers": "w"}
                 for key, kind, after in stages)


class TheDeliveryReviewDecides(JobManagerCase):
    """084C2: the one deciding review is the Job's delivery review (`stage_roles.delivery_review`), whatever its key
    and however many review pairs precede it."""

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)
        from .fixtures import job, stage
        after = lambda key: [{"job_id": "job-d", "kind": key}]  # noqa: E731
        submit(self.jobs, submission(jobs=[
            job("job-a", stages=[stage("implementation"),
                                 stage("review", depends_on=[{"job_id": "job-a", "kind": "implementation"}])]),
            job("job-d", stages=[stage("design"), stage("design-review", depends_on=after("design")),
                                 stage("implementation", depends_on=after("design-review")),
                                 stage("review", depends_on=after("implementation"))])]))

    def candidate(self, job_id, records=None):
        from contextlib import nullcontext
        from baton_v12.job_manager import projection, review_verdicts, stage_roles
        completed = lambda store, operations, snapshot: {  # noqa: E731
            row["stage_id"]: {"state": "completed", "episode": {"attempt_id": "attempt-" + row["kind"]}}
            for row in snapshot["stages_by_job"][job_id]}
        frozen_ = nullcontext() if records is None else mock.patch.object(stage_roles, "job_stages",
                                                                          return_value=records)
        with mock.patch.object(projection, "stage_states", side_effect=completed), frozen_, \
                mock.patch.object(review_verdicts, "matching", return_value=None) as matching, \
                self.assertRaises(ContractRefusal) as refused:
            job_integration.accepted_candidate(self.jobs, job_id, Unobserved(), None)
        return str(refused.exception), matching

    def test_a_completed_design_code_run_is_decided_by_its_final_review(self):
        message, matching = self.candidate("job-d")
        self.assertIn(job_integration.NO_ACCEPTED, message)
        self.assertEqual(matching.call_args.kwargs["attempt_id"], "attempt-review")

    def test_the_delivery_review_of_any_key_decides(self):
        records = frozen(("implementation", "review", ["review"]), ("review", "produce", []))
        message, matching = self.candidate("job-a", records)
        self.assertIn(job_integration.NO_ACCEPTED, message)
        self.assertEqual(matching.call_args.kwargs["attempt_id"], "attempt-implementation")

    def test_a_recovery_run_with_no_producer_is_decided_by_its_one_review(self):
        # REC-9's shape: an operation (no template stage, kind None) and the review after it.
        records = frozen(("implementation", None, []), ("review", "review", ["implementation"]))
        message, matching = self.candidate("job-a", records)
        self.assertIn(job_integration.NO_ACCEPTED, message)
        self.assertEqual(matching.call_args.kwargs["attempt_id"], "attempt-review")

    def test_a_job_with_no_delivery_review_is_refused(self):
        message, matching = self.candidate("job-a", frozen(("implementation", "produce", []),
                                                           ("review", "produce", ["implementation"])))
        self.assertIn("has no delivery review phase", message)
        matching.assert_not_called()


class TheOwnerDeclinesTheIntegrationOfItsAcceptedCandidate(JobManagerCase):
    """W386746 (owner ruling 2026-11-28): decline-integration is FINAL for the Job and bound to the Job, its
    accepted candidate and the owner's reason; one disposition per Job, also when the two acts race."""

    def setUp(self):
        super().setUp()
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)
        submit(self.jobs, submission())

    def decline(self, store=None, candidate=HEAD, reason=REASON):
        with mock.patch.object(job_integration, "accepted_candidate", return_value=(PHASES, verdict())):
            return job_integration.decline(store or self.jobs, "job-a", candidate=candidate, reason=reason, actor=ACTOR,
                                           operations=Unobserved(), control=None)

    def record(self, store=None, commit=COMMIT):
        with mock.patch.object(job_integration, "accepted_candidate", return_value=(PHASES, verdict())):
            return job_integration.record(store or self.jobs, "job-a", candidate=HEAD, target={"commit": commit, "tree": TREE},
                                          actor=ACTOR, operations=Unobserved(), control=None, adapter=ExactTreeTestAdapter())

    def journal(self, store=None):
        return (store or self.jobs)._connection.execute(
            "SELECT kind, state FROM operations WHERE kind IN (?, ?)", (job_integration.KIND, job_integration.DECLINE_KIND)).fetchall()

    def test_the_receipt_binds_the_job_its_accepted_candidate_and_the_reason(self):
        receipt = self.decline()
        self.assertEqual(receipt["action"], "decline-integration")
        self.assertEqual(receipt["job_id"], "job-a")
        self.assertEqual(receipt["reason"], REASON)
        self.assertEqual(receipt["recorded_by"], ACTOR)
        self.assertEqual(receipt["candidate"], {"checkpoint_id": "checkpoint-a", "line_id": "line-a", "verdict_id": "verdict-a",
                                                "base_object": verdict()["base_object"], "head_object": HEAD, "tree_object": TREE,
                                                "review_attempt_id": "attempt-review"})
        self.assertEqual(receipt["phases"], PHASES)
        self.assertEqual(receipt["operation_id"], job_integration.operation_of("job-a"))
        self.assertEqual(job_integration.declined_of(self.jobs, "job-a"), receipt)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_an_IDENTICAL_retry_returns_the_original_receipt_also_after_a_restart(self):
        first = self.decline()
        self.instants.append("2026-11-28T05:00:00.000Z")
        self.assertEqual(self.decline(), first)
        self.jobs.close()
        reopened = self.store(incarnation="jobs-2")
        self.addCleanup(reopened.close)
        self.jobs = reopened
        self.assertEqual(self.decline(), first)
        self.assertEqual(job_integration.declined_of(reopened, "job-a"), first)
        self.assertEqual([tuple(row) for row in self.journal()], [(job_integration.DECLINE_KIND, "committed")])

    def test_a_CONFLICTING_decision_is_refused_and_names_the_existing_disposition(self):
        first = self.decline()
        for label, call in (("another reason", lambda: self.decline(reason="changed my mind")),
                            ("another candidate", lambda: self.decline(candidate="2" * 40)),
                            ("record-integration", lambda: self.record())):
            with self.subTest(label), self.assertRaises(ContractRefusal) as refused:
                call()
            said = str(refused.exception)
            self.assertIn("integration was already declined by baton.slaw", said)
            self.assertIn("candidate " + HEAD, said)
            self.assertIn(REASON, said)
        self.assertEqual(job_integration.declined_of(self.jobs, "job-a"), first)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))
        self.assertEqual(len(self.journal()), 1)

    def test_a_decline_after_an_integration_is_refused_and_names_the_integration(self):
        integrated = self.record()
        with self.assertRaises(ContractRefusal) as refused:
            self.decline()
        self.assertIn("already has an integration receipt (candidate " + HEAD + ", commit " + COMMIT + ")", str(refused.exception))
        self.assertEqual(job_integration.receipt_of(self.jobs, "job-a"), integrated)
        self.assertIsNone(job_integration.declined_of(self.jobs, "job-a"))

    def test_when_the_two_RACE_exactly_one_succeeds_and_the_other_names_it(self):
        import threading
        for first, second in (("record", "decline"), ("decline", "record"), ("decline", "decline-other")):
            with self.subTest(race=(first, second)):
                self.jobs.close()
                self.setUp()
                both_checked = threading.Barrier(2, timeout=20)
                answers = {}

                def accepted(*_args, **_kwargs):
                    both_checked.wait()          # both callers are past every precondition before either commits
                    return PHASES, verdict()

                def act(name, incarnation):
                    # Opened AND closed in this thread: a SQLite connection belongs to its thread.
                    store = JobStore.open(self.job_path, authority_uuid=UUID, incarnation=incarnation, clock=self.clock)
                    try:
                        if name == "record":
                            answers[name] = job_integration.record(store, "job-a", candidate=HEAD, target={"commit": COMMIT, "tree": TREE},
                                                                   actor=ACTOR, operations=Unobserved(), control=None, adapter=ExactTreeTestAdapter())
                        else:
                            answers[name] = job_integration.decline(store, "job-a", candidate=HEAD,
                                                                    reason=REASON if name == "decline" else "another reason",
                                                                    actor=ACTOR, operations=Unobserved(), control=None)
                    except ContractRefusal as refusal:
                        answers[name] = refusal
                    finally:
                        store.close()

                with mock.patch.object(job_integration, "accepted_candidate", side_effect=accepted):
                    threads = [threading.Thread(target=act, args=(name, "racer-" + name)) for name in (first, second)]
                    for one in threads:
                        one.start()
                    for one in threads:
                        one.join(30)
                won = [name for name, answer in answers.items() if not isinstance(answer, ContractRefusal)]
                lost = [name for name, answer in answers.items() if isinstance(answer, ContractRefusal)]
                self.assertEqual(len(won), 1, answers)
                self.assertEqual(len(lost), 1, answers)
                said = str(answers[lost[0]])
                if won[0] == "record":
                    self.assertIn("already has an integration receipt", said)
                else:
                    self.assertIn("integration was already declined", said)
                self.assertEqual(len(self.journal()), 1)
                self.assertEqual(self.journal()[0]["state"], "committed")

    def test_a_missing_or_padded_reason_or_a_bad_candidate_records_nothing(self):
        for label, changed in (("empty", dict(reason="")), ("padded", dict(reason=" " + REASON)),
                               ("too long", dict(reason="x" * 1001)), ("not a reason", dict(reason=7)),
                               ("short candidate", dict(candidate=HEAD[:8])), ("not the accepted head", dict(candidate="3" * 40))):
            with self.subTest(label), self.assertRaises(ContractRefusal):
                self.decline(**changed)
        self.assertEqual(self.journal(), [])

    def test_NOT_INTEGRATED_is_read_from_the_receipt_with_every_service_stopped(self):
        before = status(self.jobs, Unobserved(), observed_at=NOW)
        self.assertNotIn("integration_declined", before["jobs"][0])
        receipt = self.decline()
        self.jobs.close()
        self.jobs = self.store(incarnation="after-restart")
        self.addCleanup(self.jobs.close)
        document = status(self.jobs, Unobserved(), observed_at=NOW)
        job = next(one for one in document["jobs"] if one["job_id"] == "job-a")
        self.assertEqual(job["integration_declined"], receipt)
        self.assertNotIn("integration", job)
        self.assertNotIn("integration_declined", next(one for one in document["jobs"] if one["job_id"] == "job-b"))
        view = job_observation.job_view(document, job)
        self.assertEqual(view["headline"], "NOT INTEGRATED")
        self.assertEqual(view["headline_reason"],
                         "Owner declined to integrate accepted candidate " + HEAD + "; reason: \"" + REASON
                         + "\"; checkpoint checkpoint-a; recorded by baton.slaw at " + receipt["recorded_at"] + ".")
        self.assertEqual(view["integration_declined"], receipt)
        self.assertIsNone(view["integration"])


class TheOwnerCommandsTakeTheirOwnOperands(unittest.TestCase):
    """W386746: `manager decline-integration` takes --reason and no target; `record-integration` the reverse."""

    def refused(self, argv):
        import contextlib, io
        from tools import job_integration_command
        with contextlib.redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit) as stopped:
            job_integration_command.main(argv)
        self.assertEqual(stopped.exception.code, 2)
        return said.getvalue()

    def test_each_verb_refuses_the_other_verbs_operands_before_opening_anything(self):
        common = ["--instance", "/nonexistent/instance.json", "--job", "job-a", "--candidate", HEAD]
        self.assertIn("decline-integration takes --reason", self.refused(["decline-integration", *common]))
        self.assertIn("decline-integration takes --reason", self.refused(["decline-integration", *common, "--reason", REASON, "--commit", COMMIT]))
        self.assertIn("record-integration takes --commit and --repository", self.refused(["record-integration", *common, "--commit", COMMIT]))
        self.assertIn("record-integration takes --commit and --repository",
                      self.refused(["record-integration", *common, "--commit", COMMIT, "--repository", "/r", "--reason", REASON]))

    def test_the_manager_routes_decline_integration_to_the_owner_command(self):
        from tools import job_integration_command, job_manager
        with mock.patch.object(job_integration_command, "main", return_value=0) as called:
            self.assertEqual(job_manager.main(["decline-integration", "--instance", "/x", "--job", "job-a"]), 0)
        self.assertEqual(called.call_args.args[0][0], "decline-integration")


class TheTargetCommitMustExist(unittest.TestCase):
    def setUp(self):
        room = tempfile.TemporaryDirectory(prefix="v12-w385263-target-")
        self.addCleanup(room.cleanup)
        self.repository = os.path.join(room.name, "target")
        environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": room.name, "GIT_CONFIG_NOSYSTEM": "1",
                       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        def git(*argv):
            return subprocess.run(["git", "-C", self.repository, *argv], env=environment, check=True,
                                  capture_output=True, text=True).stdout.strip()
        self.git = git
        os.mkdir(self.repository)
        git("init", "-q")
        with open(os.path.join(self.repository, "file"), "w") as handle:
            handle.write("candidate\n")
        git("add", "file")
        git("commit", "-q", "-m", "integrated")
        self.commit, self.tree = git("rev-parse", "HEAD"), git("rev-parse", "HEAD^{tree}")

    def test_an_existing_commit_answers_its_full_name_and_tree(self):
        self.assertEqual(job_integration.target_commit(self.repository, self.commit[:8]),
                         {"commit": self.commit, "tree": self.tree})

    def test_a_REPLACEMENT_REF_cannot_change_the_tree_a_receipt_reads(self):
        """M386429: `refs/replace/<commit>` makes ordinary Git report another
        commit's tree for the target. The receipt reads the literal objects."""
        with open(os.path.join(self.repository, "file"), "w") as handle:
            handle.write("something else\n")
        self.git("commit", "-q", "-am", "decoy")
        decoy, decoy_tree = self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}")
        self.assertNotEqual(decoy_tree, self.tree)
        self.git("replace", self.commit, decoy)
        self.assertEqual(self.git("rev-parse", self.commit + "^{tree}"), decoy_tree,
                         "the fixture's replacement really changes what ordinary Git reports")
        self.assertEqual(job_integration.target_commit(self.repository, self.commit),
                         {"commit": self.commit, "tree": self.tree})
        with mock.patch.dict(os.environ, {"GIT_NO_REPLACE_OBJECTS": "", "GIT_DIR": "/nonexistent"}):
            self.assertEqual(job_integration.target_commit(self.repository, self.commit),
                             {"commit": self.commit, "tree": self.tree})

    def test_an_absent_commit_a_relative_repository_or_a_bad_name_is_refused(self):
        for repository, commit in ((self.repository, "f" * 40), ("relative/path", self.commit), (self.repository, "HEAD~1"),
                                   (self.repository, "--all")):
            with self.subTest(repository=repository, commit=commit), self.assertRaises(ContractRefusal):
                job_integration.target_commit(repository, commit)


class OpaqueAdapter:
    name = "deterministic-non-git/1"

    def prove(self, accepted, target):
        if target != {"identity": "opaque:target", "revision": "revision:after"}:
            raise ContractRefusal("refused", "precondition", "unknown simulated target")
        return {"adapter": self.name, "verdict_id": accepted["verdict_id"],
                "candidate": accepted["head_object"], "target": target, "evidence": {"opaque": "proof:delta/applied"}}


class NativeIntegrationProof(JobManagerCase):
    """Real Git reads and owner CLI; simulated accepted-candidate/control readers.

    Repositories, index, dirty worktree, mode changes, binary blobs and deletion
    are real. The fake control readers supply only retained checkpoint identity.
    """
    def setUp(self):
        super().setUp()
        from pathlib import Path
        from baton_v12.checkpoint_profiles import GIT_PROFILE
        from baton_v12.contracts import digest
        from baton_v12.integration.ordinary_proof import GitProofAdapter
        self.room = tempfile.TemporaryDirectory(prefix="ordinary-proof-")
        self.addCleanup(self.room.cleanup)
        self.source = Path(self.room.name) / "source"
        self.target = Path(self.room.name) / "target"
        self.source.mkdir()
        self.env = {"PATH": os.environ["PATH"], "HOME": self.room.name, "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        self.git(self.source, "init", "-q", "-b", "main")
        for path, data in {"edit": b"base\x00data", "delete": b"remove me", "mode": b"#!/bin/sh\n", "stable": b"unchanged"}.items():
            (self.source / path).write_bytes(data)
        self.base = self.commit(self.source)
        self.git(self.source, "clone", "-q", str(self.source), str(self.target))
        (self.source / "edit").write_bytes(b"reviewed\x00bytes\xff")
        (self.source / "delete").unlink()
        (self.source / "mode").chmod(0o755)
        (self.source / "added").write_bytes(b"new\n")
        self.head = self.commit(self.source)
        self.git(self.source, "update-ref", "refs/checkpoints/reviewed", self.head)
        self.tree = self.git(self.source, "rev-parse", "HEAD^{tree}")
        self.accepted = verdict(base_object=self.base, head_object=self.head, tree_object=self.tree)
        paths = ["added", "delete", "edit", "mode"]
        self.evidence = {"base": self.base, "head": self.head, "tree": self.tree, "paths": paths,
                         "path_set_digest": digest(paths), "profile": GIT_PROFILE, "reference": "refs/checkpoints/reviewed"}
        self.eligible = {"line_id": "line-a", "checkpoint_id": "checkpoint-a", "verdict_id": "verdict-a",
                         "checkpoint_digest": "sha256:retained", "evidence": self.evidence}
        (self.target / "unrelated").write_bytes(b"intervening edit")
        self.prior = self.commit(self.target)
        self.apply()
        self.revision = self.commit(self.target)
        self.jobs = self.store()
        self.addCleanup(self.jobs.close)
        submit(self.jobs, submission())
        self.adapter = GitProofAdapter(None, repository=str(self.target))
        from baton_v12.worker_manager import review_cycles
        for patch in (mock.patch.object(job_integration, "accepted_candidate", side_effect=lambda *a: (PHASES, dict(self.accepted))),
                      mock.patch.object(review_cycles, "integration_checkpoint", side_effect=lambda *a: self.eligible),
                      mock.patch.object(review_cycles, "line_of", return_value={"line_path": str(self.source)})):
            patch.start()
            self.addCleanup(patch.stop)

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo):
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-qm", "fixture")
        return self.git(repo, "rev-parse", "HEAD")

    def apply(self):
        for name in ("edit", "mode", "added"):
            (self.target / name).write_bytes((self.source / name).read_bytes())
        (self.target / "mode").chmod(0o755)
        (self.target / "delete").unlink()

    def selected(self):
        return {"repository": str(self.target), "reference": "refs/heads/main", "revision": self.revision}

    def record(self, **kwargs):
        args = dict(candidate=self.head, target=self.selected(), actor=ACTOR, operations=Unobserved(),
                    control=None, adapter=self.adapter)
        args.update(kwargs)
        return job_integration.record(self.jobs, "job-a", **args)

    def snapshot(self):
        import hashlib
        return {str(path.relative_to(self.target)): (path.stat().st_mode, hashlib.sha256(path.read_bytes()).hexdigest())
                for path in self.target.rglob("*") if path.is_file()}

    def text_case(self, defect=None):
        """Two touched text files, separate evidence/target repositories.

        Shifted hunks, insertion/deletion, CRLF and a missing final newline
        exercise bytes rather than a whole-file overwrite or a text-mode read.
        """
        from baton_v12.contracts import digest
        if not hasattr(self, "text_fixture_base"):
            self.text_fixture_base = self.base
        self.git(self.source, "reset", "--hard", self.text_fixture_base)
        original = b"".join((f"unique line {i}\r\n".encode() for i in range(60))) + b"last line"
        if defect == "ambiguous":
            original = original + b"\n" + original
        for name in ("text-one", "text-two"):
            (self.source / name).write_bytes(original)
        self.base = self.commit(self.source)
        reviewed = original.replace(b"unique line 25\r\n", b"reviewed replacement\r\n", 1)
        reviewed = reviewed.replace(b"unique line 45\r\n", b"reviewed insertion\r\nunique line 45\r\n", 1)
        reviewed = reviewed.replace(b"unique line 46\r\n", b"", 1)
        for name in ("text-one", "text-two"):
            (self.source / name).write_bytes(reviewed)
        self.head = self.commit(self.source)
        self.tree = self.git(self.source, "rev-parse", "HEAD^{tree}")
        self.git(self.source, "update-ref", "refs/checkpoints/reviewed", self.head)
        self.accepted.update(base_object=self.base, head_object=self.head, tree_object=self.tree)
        paths = ["text-one", "text-two"]
        self.evidence.update(base=self.base, head=self.head, tree=self.tree, paths=paths, path_set_digest=digest(paths))
        self.git(self.target, "fetch", "-q", str(self.source), self.base)
        self.git(self.target, "reset", "--hard", self.base)
        advanced = original.replace(b"unique line 3\r\n", b"intervening A\r\nintervening B\r\n", 1)
        advanced = advanced.replace(b"unique line 8\r\n", b"", 1)
        if defect in ("overlap", "context"):
            line = 25 if defect == "overlap" else 24
            advanced = advanced.replace(f"unique line {line}\r\n".encode(), b"intervening conflict\r\n", 1)
        elif defect == "duplicated":
            advanced += b"\n" + original
        elif defect == "missing-context":
            advanced = advanced.replace(b"unique line 24\r\n", b"", 1)
        elif defect == "binary":
            advanced += b"\0binary"
        elif defect == "non-utf8":
            advanced += b"\xff"
        for name in paths:
            (self.target / name).write_bytes(advanced)
        if defect == "mode":
            (self.target / "text-one").chmod(0o755)
        elif defect == "type":
            (self.target / "text-one").unlink()
            (self.target / "text-one").symlink_to("text-two")
        self.prior = self.commit(self.target)
        result = advanced.replace(b"unique line 25\r\n", b"reviewed replacement\r\n", 1)
        result = result.replace(b"unique line 45\r\n", b"reviewed insertion\r\nunique line 45\r\n", 1)
        result = result.replace(b"unique line 46\r\n", b"", 1)
        if defect == "overlap":
            result = result.replace(b"intervening conflict\r\n", b"reviewed replacement\r\n", 1)
        for name in paths:
            if (self.target / name).is_symlink():
                (self.target / name).unlink()
            (self.target / name).write_bytes(result)
            (self.target / name).chmod(0o644)
        if defect == "lost":
            (self.target / "text-two").write_bytes(reviewed)
        self.revision = self.commit(self.target)

    def appended_sections_case(self):
        """One shared text file to which the candidate appends its own section.

        The 04D batch scenario: another accepted change appends an adjacent
        section to the same file inside the same owner commit.
        """
        from baton_v12.contracts import digest
        self.git(self.source, "reset", "--hard", self.base)
        self.shared_original = b"".join(f"shared line {i}\n".encode() for i in range(20))
        (self.source / "TESTING.md").write_bytes(self.shared_original)
        self.base = self.commit(self.source)
        self.shared_reviewed = self.shared_original + b"\n## reviewed section\nreviewed body\n"
        (self.source / "TESTING.md").write_bytes(self.shared_reviewed)
        self.head = self.commit(self.source)
        self.tree = self.git(self.source, "rev-parse", "HEAD^{tree}")
        self.git(self.source, "update-ref", "refs/checkpoints/reviewed", self.head)
        self.accepted.update(base_object=self.base, head_object=self.head, tree_object=self.tree)
        paths = ["TESTING.md"]
        self.evidence.update(base=self.base, head=self.head, tree=self.tree, paths=paths, path_set_digest=digest(paths))
        self.git(self.target, "fetch", "-q", str(self.source), self.base)
        self.git(self.target, "reset", "--hard", self.base)

    def test_reviewed_candidate_can_have_merge_parents(self):
        merged = self.git(self.source, "commit-tree", self.tree, "-p", self.head, "-p", self.base,
                          "-m", "agent merge")
        self.git(self.source, "update-ref", "refs/checkpoints/reviewed", merged)
        self.head = self.accepted["head_object"] = self.evidence["head"] = merged
        receipt = self.record()
        self.assertEqual(receipt["proof"]["candidate"], merged)
        self.assertEqual(receipt["proof"]["evidence"]["method"], "reviewed-delta")

    def test_disjoint_text_owner_cli_readonly_restart_and_exact_replay(self):
        self.text_case()
        self.owner_cli_readonly_restart_and_exact_replay()

    def test_disjoint_text_refuses_unprovable_or_inexact_applications(self):
        for defect in ("overlap", "context", "ambiguous", "duplicated", "missing-context", "binary", "non-utf8", "mode", "type", "lost"):
            with self.subTest(defect=defect):
                self.text_case(defect)
                before = self.snapshot()
                with self.assertRaises(ContractRefusal):
                    self.record()
                self.assertEqual(self.snapshot(), before)
                self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_disjoint_text_refuses_unsupported_intervening_history(self):
        self.text_case()
        tree = self.git(self.target, "rev-parse", self.prior + "^{tree}")
        merge = self.git(self.target, "commit-tree", tree, "-p", self.prior, "-p", self.base, "-m", "intervening merge")
        result_tree = self.git(self.target, "rev-parse", self.revision + "^{tree}")
        self.revision = self.git(self.target, "commit-tree", result_tree, "-p", merge, "-m", "application")
        self.git(self.target, "update-ref", "refs/heads/main", self.revision)
        before = self.snapshot()
        with self.assertRaisesRegex(ContractRefusal, "intervening history"):
            self.record()
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_owner_cli_advanced_other_repository_readonly_and_restart_replay(self):
        self.owner_cli_readonly_restart_and_exact_replay()

    def owner_cli_readonly_restart_and_exact_replay(self):
        import contextlib
        import io
        import json
        from tools import job_finish, job_integration_command, manual_job
        from baton_v12.worker_manager import ControlStore
        # Dirty index and worktree must be irrelevant and byte-identical afterwards.
        (self.target / "stable").write_bytes(b"staged unrelated data")
        self.git(self.target, "add", "stable")
        (self.target / "stable").write_bytes(b"unstaged unrelated data")
        before = self.snapshot()
        selector = {"job_store": self.job_path, "authority_uuid": UUID, "control_store": "simulation"}
        argv = ["record-integration", "--instance", "/simulation.json", "--job", "job-a", "--candidate", self.head,
                "--repository", str(self.target), "--commit", self.revision, "--reference", "refs/heads/main"]
        self.jobs.close()
        with mock.patch.object(job_integration_command.instance, "read", return_value=selector), \
                mock.patch.object(job_integration_command.instance, "verify"), \
                mock.patch.object(manual_job, "_owner_actor", return_value=ACTOR), \
                mock.patch.object(job_finish, "after_integration", side_effect=[dict(job="J", closed=True, archived=True, result="finished", exits=[]),
                                                                                   dict(job="J", closed=True, archived=True, result="already finished and archived", exits=[])]), \
                mock.patch.object(ControlStore, "open_readonly", side_effect=lambda *a, **kw: contextlib.nullcontext(None)):
            # 0A8: the Job closure after the record is SIMULATED here (no instance), answering differently each time;
            # stdout stays the byte-identical receipt (DESIGN REV-9). tests.tools.test_terminal_job_archive runs it for real.
            first, replay = io.StringIO(), io.StringIO()
            job_integration_command.main(argv, clock=self.clock, stream=first)
            # A retry replays without asking the adapter to reconstruct evidence.
            with mock.patch.object(type(self.adapter), "prove", side_effect=AssertionError("replayed")):
                job_integration_command.main(argv, clock=self.clock, stream=replay)
            self.assertEqual(first.getvalue(), replay.getvalue())
        receipt = json.loads(first.getvalue())
        self.assertEqual(receipt["proof"]["evidence"]["method"], "reviewed-delta")
        self.assertEqual(receipt["proof"]["verdict_id"], "verdict-a")
        self.assertEqual(receipt["target"], self.selected())
        self.assertEqual(self.snapshot(), before)
        self.jobs = self.store(incarnation="reopened")
        self.addCleanup(self.jobs.close)
        document = status(self.jobs, Unobserved(), observed_at=NOW)
        job = next(row for row in document["jobs"] if row["job_id"] == "job-a")
        self.assertEqual(job_observation.job_view(document, job)["headline"], "DONE")
        with self.assertRaises(ContractRefusal):
            self.record(target={**self.selected(), "reference": "refs/heads/other"})
        with self.assertRaises(ContractRefusal):
            job_integration.decline(self.jobs, "job-a", candidate=self.head, reason="no", actor=ACTOR, operations=Unobserved(), control=None)

    def test_preimage_changed_before_application_refuses(self):
        self.git(self.target, "reset", "--hard", self.prior)
        (self.target / "edit").write_bytes(b"other author")
        self.commit(self.target)
        self.apply()
        self.revision = self.commit(self.target)
        with self.assertRaisesRegex(ContractRefusal, "preimage"):
            self.record()
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_altered_reviewed_mode_or_content_and_a_lost_deletion_are_refused(self):
        for defect in ("mode", "delete", "data"):
            with self.subTest(defect=defect):
                self.git(self.target, "reset", "--hard", self.prior)
                self.apply()
                if defect == "mode":
                    (self.target / "mode").chmod(0o644)
                elif defect == "delete":
                    (self.target / "delete").write_bytes(b"remove me")
                else:
                    (self.target / "edit").write_bytes(b"wrong data")
                self.revision = self.commit(self.target)
                with self.assertRaises(ContractRefusal):
                    self.record()
                self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_a_batch_commit_with_disjoint_other_content_is_accepted_and_listed(self):
        """04D: one owner commit lands this candidate among other reviewed changes.

        Every path this candidate touched ends in its reviewed bytes; the other
        changes (an added file, a removed intervening file) are other content
        the receipt lists, no longer a refusal."""
        self.git(self.target, "reset", "--hard", self.prior)
        self.apply()
        (self.target / "other-feature").write_bytes(b"another accepted candidate\n")
        (self.target / "unrelated").unlink()
        self.revision = self.commit(self.target)
        receipt = self.record()
        evidence = receipt["proof"]["evidence"]
        self.assertEqual(evidence["method"], "reviewed-delta")
        self.assertEqual(evidence["merged_paths"], [])
        self.assertEqual(evidence["other_content"], ["other-feature", "unrelated"])

    def test_a_landing_commit_behind_main_with_a_stale_mirror_is_proved_in_the_target(self):
        """059 (rc.7 field case): the owner's main moved on after the landing
        commit, and the retained line (the instance's source mirror) has none
        of the target's commits. The branch is read in --repository and lists
        every revision reachable from its tip; a revision off the branch still
        refuses, naming the branch and repository."""
        landed = self.revision
        self.git(self.target, "checkout", "-q", "-b", "side", self.prior)
        (self.target / "side").write_bytes(b"off main\n")
        off = self.commit(self.target)
        self.git(self.target, "checkout", "-q", "main")
        (self.target / "later").write_bytes(b"main moved on\n")
        self.commit(self.target)
        self.assertNotEqual(subprocess.run(["git", "-C", str(self.source), "cat-file", "-e", landed],
                                           env=self.env, capture_output=True).returncode, 0)
        with self.assertRaisesRegex(ContractRefusal, "refs/heads/main in " + str(self.target) + " does not list the target revision " + off):
            self.record(target={**self.selected(), "revision": off})
        receipt = self.record()
        self.assertEqual(receipt["target"]["revision"], landed)

    def test_adjacent_appended_sections_on_a_shared_file_merge_and_are_listed(self):
        self.appended_sections_case()
        (self.target / "TESTING.md").write_bytes(self.shared_reviewed + b"\n## other section\nanother accepted candidate\n")
        (self.target / "other-feature").write_bytes(b"another accepted candidate\n")
        self.revision = self.commit(self.target)
        receipt = self.record()
        evidence = receipt["proof"]["evidence"]
        self.assertEqual(evidence["method"], "reviewed-delta")
        self.assertEqual(evidence["merged_paths"], ["TESTING.md"])
        self.assertEqual(evidence["other_content"], ["other-feature"])

    def test_an_altered_reviewed_hunk_in_the_batch_commit_is_refused(self):
        self.appended_sections_case()
        altered = self.shared_original + b"\n## reviewed section\naltered body\n\n## other section\nanother accepted candidate\n"
        (self.target / "TESTING.md").write_bytes(altered)
        self.revision = self.commit(self.target)
        before = self.snapshot()
        with self.assertRaisesRegex(ContractRefusal, "altered or cannot be proven intact"):
            self.record()
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    # 04D round 2: the real batch shape (d97dca02c, parent == base ac28573cb).
    # Another candidate's section landed BETWEEN the base's last lines and
    # this candidate's reviewed append, so the reviewed fragment (base context
    # plus the reviewed section) never occurs contiguously in the target.
    OTHER = b"\n## other section\nanother accepted candidate\n"
    REVIEWED = b"\n## reviewed section\nreviewed body\n"

    def test_d97dca02c_another_section_before_the_reviewed_append_is_recorded(self):
        self.appended_sections_case()
        (self.target / "TESTING.md").write_bytes(self.shared_original + self.OTHER + self.REVIEWED)
        self.revision = self.commit(self.target)
        receipt = self.record()
        evidence = receipt["proof"]["evidence"]
        self.assertEqual(evidence["method"], "reviewed-delta")
        self.assertEqual(evidence["merged_paths"], ["TESTING.md"])
        self.assertEqual(evidence["other_content"], [])

    def test_a_reviewed_insertion_inside_base_text_keeps_its_place_among_other_insertions(self):
        """A mid-file pure insertion with other content on both of its sides."""
        self.appended_sections_case()
        lines = self.shared_original.splitlines(keepends=True)
        reviewed = b"".join(lines[:10]) + b"reviewed middle\n" + b"".join(lines[10:])
        self.shared_reviewed = reviewed
        (self.source / "TESTING.md").write_bytes(reviewed)
        self.head = self.commit(self.source)
        self.tree = self.git(self.source, "rev-parse", "HEAD^{tree}")
        self.git(self.source, "update-ref", "refs/checkpoints/reviewed", self.head)
        self.accepted.update(head_object=self.head, tree_object=self.tree)
        self.evidence.update(head=self.head, tree=self.tree)
        (self.target / "TESTING.md").write_bytes(b"".join(lines[:10]) + b"other before\nreviewed middle\nother after\n" + b"".join(lines[10:]) + self.OTHER)
        self.revision = self.commit(self.target)
        self.assertEqual(self.record()["proof"]["evidence"]["merged_paths"], ["TESTING.md"])

    def test_a_reviewed_insertion_that_is_split_reordered_duplicated_or_loses_a_base_line_is_refused(self):
        self.appended_sections_case()
        for defect, reason in (("split", "does not occur intact"),
                               ("reordered-lines", "does not occur intact"),
                               ("above-its-context", "out of order"),
                               ("duplicated", "more than once"),
                               ("base-line-removed", "base line")):
            with self.subTest(defect=defect):
                self.git(self.target, "reset", "--hard", self.base)
                original = self.shared_original
                lines = original.splitlines(keepends=True)
                content = {
                    "split": original + b"\n## reviewed section\n" + self.OTHER + b"reviewed body\n",
                    "reordered-lines": original + self.OTHER + b"\nreviewed body\n## reviewed section\n",
                    "above-its-context": b"".join(lines[:-1]) + self.REVIEWED + self.OTHER + lines[-1],
                    "duplicated": original + self.REVIEWED + self.OTHER + self.REVIEWED,
                    "base-line-removed": b"".join(lines[:5] + lines[6:]) + self.OTHER + self.REVIEWED,
                }[defect]
                (self.target / "TESTING.md").write_bytes(content)
                self.revision = self.commit(self.target)
                before = self.snapshot()
                with self.assertRaisesRegex(ContractRefusal, "TESTING.md.*" + reason + "|" + reason + ".*TESTING.md"):
                    self.record()
                self.assertEqual(self.snapshot(), before)
                self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_a_dropped_reviewed_file_in_the_batch_commit_is_refused(self):
        self.git(self.target, "reset", "--hard", self.prior)
        self.apply()
        (self.target / "added").unlink()
        (self.target / "other-feature").write_bytes(b"another accepted candidate\n")
        self.revision = self.commit(self.target)
        with self.assertRaisesRegex(ContractRefusal, "added is missing from the target commit"):
            self.record()
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_wrong_target_verdict_fabrication_and_missing_evidence_refuse(self):
        for target in ({**self.selected(), "reference": "refs/heads/absent"},
                       {**self.selected(), "repository": str(self.source)},
                       {**self.selected(), "proof": {"asserted": True}}):
            with self.subTest(target=target), self.assertRaises(ContractRefusal):
                self.record(target=target)
        with self.assertRaises(ContractRefusal):
            self.record(adapter=None)
        self.eligible["verdict_id"] = "wrong"
        with self.assertRaises(ContractRefusal):
            self.record()
        self.eligible["verdict_id"] = "verdict-a"
        self.git(self.source, "update-ref", "-d", "refs/checkpoints/reviewed")
        with self.assertRaises(ContractRefusal):
            self.record()
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_merge_application_is_unsupported(self):
        tree = self.git(self.target, "rev-parse", "HEAD^{tree}")
        merge = self.git(self.target, "commit-tree", tree, "-p", self.prior, "-p", self.base, "-m", "ambiguous")
        self.git(self.target, "update-ref", "refs/heads/main", merge)
        self.revision = merge
        with self.assertRaisesRegex(ContractRefusal, "parent"):
            self.record()

    def test_old_exact_tree_git_path_still_works(self):
        from baton_v12.integration.ordinary_proof import GitProofAdapter
        receipt = self.record(target={"commit": self.head, "tree": self.tree},
                              adapter=GitProofAdapter(None, repository=str(self.source)))
        self.assertEqual(receipt["target"], {"commit": self.head, "tree": self.tree})
        self.assertEqual(receipt["proof"]["evidence"]["method"], "exact-tree")

    def test_adapter_answer_must_bind_the_current_verdict_candidate_and_target(self):
        for member, value in (("verdict_id", "another-verdict"), ("candidate", "another-candidate"),
                              ("target", {"revision": "elsewhere"}), ("adapter", "unconfigured")):
            with self.subTest(member=member):
                answer = {"adapter": self.adapter.name, "verdict_id": "verdict-a", "candidate": self.head,
                          "target": self.selected(), "evidence": "simulated malformed adapter answer"}
                answer[member] = value
                with mock.patch.object(self.adapter, "prove", return_value=answer), self.assertRaises(ContractRefusal):
                    self.record()
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_historical_receipt_replays_without_a_new_proof_or_byte_changes(self):
        from baton_v12.job_manager.store import job_signature
        target = {"commit": self.head, "tree": self.tree}
        operation = job_integration.operation_of("job-a")
        signature = job_signature(job_integration.KIND, {"job_id": "job-a", "candidate": self.head, "commit": self.head})
        old = {"job_id": "job-a", "action": "record-integration", "operation_id": operation,
               "recorded_at": NOW, "recorded_by": ACTOR, "candidate": self.accepted, "target": target, "phases": PHASES}
        self.jobs.transact(operation, job_integration.KIND, signature, lambda connection: old)
        self.jobs.close()
        self.jobs = self.store(incarnation="historical-restart")
        self.addCleanup(self.jobs.close)
        self.assertEqual(self.record(target=target, adapter=None), old)
        self.assertNotIn("proof", job_integration.receipt_of(self.jobs, "job-a"))

    def test_owner_cli_authentication_failure_records_nothing(self):
        from tools import job_integration_command, manual_job
        argv = ["record-integration", "--instance", "/simulation.json", "--job", "job-a", "--candidate", self.head,
                "--repository", str(self.target), "--commit", self.revision, "--reference", "refs/heads/main"]
        with mock.patch.object(job_integration_command.instance, "read", return_value={}), \
                mock.patch.object(job_integration_command.instance, "verify"), \
                mock.patch.object(manual_job, "_owner_actor", side_effect=ContractRefusal("refused", "precondition", "not owner")), \
                mock.patch.object(type(self.adapter), "prove", side_effect=AssertionError("unauthenticated proof")):
            with self.assertRaisesRegex(ContractRefusal, "not owner"):
                job_integration_command.main(argv)
        self.assertIsNone(job_integration.receipt_of(self.jobs, "job-a"))

    def test_opaque_references_use_the_generic_decision_path(self):
        self.accepted.update(base_object="base:opaque", head_object="candidate:opaque", tree_object="content:opaque")
        selected = {"identity": "opaque:target", "revision": "revision:after"}
        receipt = self.record(candidate="candidate:opaque", target=selected, adapter=OpaqueAdapter())
        self.assertEqual(receipt["proof"]["evidence"], {"opaque": "proof:delta/applied"})
        self.assertEqual(receipt["candidate"]["base_object"], "base:opaque")
        self.jobs.close()
        self.jobs = self.store(incarnation="opaque-restart")
        self.addCleanup(self.jobs.close)
        self.assertEqual(self.record(candidate="candidate:opaque", target=selected, adapter=OpaqueAdapter()), receipt)
        document = status(self.jobs, Unobserved(), observed_at=NOW)
        self.assertEqual(job_observation.job_view(document, document["jobs"][0])["headline"], "DONE")


if __name__ == "__main__":
    unittest.main()
