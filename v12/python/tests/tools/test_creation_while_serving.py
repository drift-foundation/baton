"""W386365: an ordinary creation asked of an instance whose manager is SERVING.

THE FIELD BLOCKER THIS REPRODUCES AND CLOSES. Run M386364 started the stack
and then called `manager create`; the command needed the manager-instance
guard the serving manager holds for life, and was refused as a second manager.
Nothing could be submitted to a running instance.

WHAT IS REAL HERE. The instance is installed and configured by the product's
own installer and `pool compose-worker`. The serving side is the real
`job_manager serve` command in this process: the real Job, control and
Authority stores, the real guard, the real sweep and the real composition,
with a deterministic engine and the checkpoint-profile seam every connected
serving case uses. THE OPERATOR'S COMMAND RUNS IN ANOTHER PROCESS, because the
guard is a file lock and only a second process meets it as the field did.

Nothing reaches an engine, a provider or a network.
"""
from tests.tools.test_connected_creation import fixture_job_id

import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from baton_v12.worker_manager import ControlStore, workspaces

from tools import bootstrap, job_manager, stage_execution
from tools.creation_ports import instance_identity

from tests.tools import test_connected_creation

PYTHON_ROOT = Path(__file__).resolve().parents[2]
FACTORY = "tests.tools.test_creation_while_serving:factory"
# What `factory` composes from. One serving case at a time owns it.
SERVING = {}


def factory(job_store, control_store):
    """The serving command's operations: the real composition over the
    configuration AS IT IS NOW, with the deterministic seams injected."""
    SERVING["composed"] += 1
    return stage_execution.operations_from(
        json.loads(Path(SERVING["configuration"]).read_text()), job_store,
        control_store, engine_run=SERVING["engine"],
        credential_provider=SERVING.get("credential_provider", lambda provider, reference: "a-secret"),
        checkout=SERVING["checkout"], checkpoint_profile=SERVING["profile"])


def observing(job_store, control_store):
    """The publisher's read-only observation, over the same configuration."""
    return stage_execution.observation_from(
        json.loads(Path(SERVING["configuration"]).read_text()), job_store,
        control_store, checkout=SERVING["checkout"])


class ServingCase(test_connected_creation.ConnectedCreationCase):
    """One reusable instance with two composed workers and no Job."""

    BASE = "a" * 40
    SOURCE = "/srv/the-owners-source"

    @staticmethod
    def git(argv, **named):
        if argv[1] == "clone":
            place = Path(argv[-1])
            (place / "objects" / "info").mkdir(parents=True, exist_ok=True)
            (place / "refs").mkdir(parents=True, exist_ok=True)
            (place / "HEAD").write_text("ref: refs/heads/main\n")
        if "rev-parse" in argv and "--verify" not in argv:
            return SimpleNamespace(returncode=0, stdout=argv[2], stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def bootstrapped(self, document, *operands):
        document.pop("state_root", None) if "--project" in operands else None
        place = os.path.join(self.root, f"inputs-{len(os.listdir(self.root))}.json")
        Path(place).write_text(json.dumps(document))
        said = {"command": "baton-v12-stack", "frozen": True, "python": "3.13.7", "platform": "Linux", "machine": "x86_64",
                "schema_assets": {"agent-session-1.0": 10, "input-manifest-template": 30, "worker-control-1.0": 20},
                "native_rpds": str(Path(self.stand_in_runtime()) / "_internal" / "lib.so")}
        out = io.StringIO()
        with mock.patch.object(bootstrap, "_identity_of", lambda command, runtime=None, distro=None: said):
            code = bootstrap.main(["--inputs", place, *operands, "--repository-source", self.SOURCE], stream=out, runner=self.git)
        self.assertEqual(code, 0, out.getvalue())

    def pool(self, *, two_codex=False, codex_review=False):
        """Install, compose two workers by the product's own verb, configure."""
        from baton_v12.worker_manager import source_boundary
        from tests.job_manager.test_review_driver import Profile
        from tests.tools.test_single_worker import Engine
        from tools import pool

        profile = Profile()
        common = dict(jobs=[], line_declared_base=self.BASE, canonical_target_id=self.BASE, checkpoint_profile=profile.name)
        self.bootstrapped(self.document(workers=[], **common), *test_connected_creation.test_bootstrap.placing(self.state), "--distro", self.stand_in_runtime())
        self.owned = instance_identity(self.state)
        with ControlStore.open(self.owned["control_store"], incarnation="manager-0", clock=lambda: "2026-09-02T00:00:00.000Z"):
            pass
        before = self.configuration()
        task = os.path.join(self.state, "state", "task", "installed-task.json")
        os.makedirs(os.path.dirname(task), exist_ok=True)
        held = json.loads(Path(self.config["task_document"]).read_bytes())
        held["task_id"] = "installed-task"
        Path(task).write_bytes(json.dumps(held, sort_keys=True).encode())
        # A record LOCATOR this case writes itself in its disposable checkout.
        record_path = "work/records/2026/08/finding-v12-work-tags/findings/finding-v12-work-label-protocol-cli"
        record = Path(self.checkout, record_path)
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Finding\n")
        (record / "PLAN.md").write_text("# Plan\n")
        lanes = [("impl-a", "implementation", "baton.impl-a"), ("review-a", "review", "baton.reviewer")]
        if two_codex:
            lanes.append(("impl-b", "implementation", "baton.impl-b"))
        workers = []
        for worker_id, role, participant in lanes:
            codex = two_codex and (role == "implementation" or codex_review and role == "review")
            build = "0.169.0" if codex else "2.1.247"
            # 06D: every provider worker names its model and level; Fable is tier 2, so only the two-Codex reviewer runs it.
            model = "gpt-6-astra" if codex else "claude-fable-5" if two_codex else "claude-opus-5-5"
            selected = dict(provider="codex" if codex else "claude", requested_model=model, reported_identity=model,
                            cli_build=build, reasoning_level="high" if model == "claude-fable-5" else "medium")
            worker = pool.composed(before, template_version=pool.TEMPLATE_VERSION, worker_id=worker_id, role=role, participant=participant,
                image_reference="baton-v12-worker:test", image_digest=self.config["image_digest"], cli_build=build,
                network=self.config["network"], credential_sources=os.path.join(self.root, "credential-sources.json"),
                credentials=["codex=operator-file:" + worker_id if codex else "claude=operator-file:w202663-development"],
                workspace_group=self.config["workspace_group"], task_document=task, record_path=record_path, checkout=self.checkout,
                verifier_layout=source_boundary.image_layout_marker(), provider_selection=selected)["worker"]
            workers.append(worker)
        carried = {name: before[name] for name in ("integration_target", "integration_workspace") if before.get(name)}
        self.bootstrapped(self.document(workers=workers, **common, **carried))
        self.place = self.configuration()["workers"][0]["deployment"]["workspace_storage"]
        self.engine = Engine()
        SERVING.clear()
        SERVING.update(configuration=os.path.join(self.state, "deployment.json"), engine=self.engine,
                       checkout=self.checkout, profile=profile, composed=0)
        self.addCleanup(SERVING.clear)
        self.register_creation_project()

    # -- the operator's command, in its own process --------------------------

    def command(self, task, statement, *extra):
        project = self.creation_project
        if "--implementation-worker" in extra:
            project = self.creation_projects[extra[extra.index("--implementation-worker") + 1]]
        argv = [sys.executable, "-B", "-m", "tools.job_manager", *self.argv(task=task, statement=statement, project=project), *extra]
        started = time.monotonic()
        done = subprocess.run(argv, cwd=str(PYTHON_ROOT), capture_output=True, text=True, timeout=120,
                              env=dict(os.environ, PYTHONPATH=os.pathsep.join(["src", "."]), PYTHONDONTWRITEBYTECODE="1"))
        return SimpleNamespace(code=done.returncode, out=done.stdout, err=done.stderr, seconds=time.monotonic() - started,
                               said=json.loads(done.stdout) if done.stdout.strip() else None)

    def together(self, *commands):
        """Several commands at once, each in its own process."""
        answers = [None] * len(commands)

        def run(index, operands):
            answers[index] = self.command(*operands)

        threads = [threading.Thread(target=run, args=one) for one in enumerate(commands)]
        for one in threads:
            one.start()
        for one in threads:
            one.join(150)
        return answers

    # -- the serving manager, in this process --------------------------------

    def serve(self, script=None, *, expect=None):
        """Run the real `serve` command here while `script` acts from a
        second thread; the script's end stops the manager politely.

        `serve` installs its signal handlers, which only the main thread may
        do -- so the manager runs here and the operator runs beside it.
        """
        failed, ended, said = [], threading.Event(), io.StringIO()

        def before_serve(number, frame):
            pass

        def driven():
            try:
                limit = time.monotonic() + 60
                if script is None:
                    self.assertTrue(ended.wait(60), "the expected manager interruption never occurred")
                    return
                # Instance ownership can precede the serving loop's stop handler.
                while signal.getsignal(signal.SIGTERM) is before_serve and not ended.wait(0.02):
                    self.assertLess(time.monotonic(), limit, "the manager never installed its stop handler")
                if not ended.is_set():
                    script()
            except BaseException as failure:
                failed.append(failure)
            finally:
                if not ended.is_set():
                    os.kill(os.getpid(), signal.SIGTERM)

        kept = {one: signal.getsignal(one) for one in (signal.SIGINT, signal.SIGTERM)}
        # A manager that failed before installing its own handler must not
        # leave the script's stop signal to end the test process.
        signal.signal(signal.SIGTERM, before_serve)
        beside = threading.Thread(target=driven)
        beside.start()
        raised = None
        try:
            code = job_manager.serve_main(
                ["--store", self.owned["job_store"], "--incarnation", "manager-1", "--authority-uuid", self.owned["authority_uuid"],
                 "--control", self.owned["control_store"], "--operations", FACTORY, "--interval", "1"], stream=said)
        except BaseException as failure:
            raised = failure
        finally:
            ended.set()
            beside.join(200)
            for one, handler in kept.items():
                signal.signal(one, handler)
        if failed:
            raise failed[0]
        if expect is not None:
            self.assertIsInstance(raised, expect)
            return raised
        if raised is not None:
            raise raised
        self.assertEqual(code, 0)
        return json.loads(said.getvalue())

    # -- readers -------------------------------------------------------------

    def works(self, *work_ids):
        """`(projection or None, creation record or None)` per Work."""
        from baton_v12.authority.api import Authority

        with Authority.open_readonly(self.owned["authority_store"], expected_authority_uuid=self.owned["authority_uuid"]) as held:
            made = {one: held.work_creation(one) for one in work_ids}
            return {one: (None if made[one] is None else held.project_work(one), made[one]) for one in work_ids}

    def recorded(self):
        """What the Job store holds. Opened and closed here, because the
        operator's thread reads it too and a handle belongs to one thread."""
        from baton_v12.job_manager import JobStore, creation

        store = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="reader-1",
                              clock=job_manager._utc_clock())
        try:
            return self._recorded(store, creation)
        finally:
            store.close()

    @staticmethod
    def _recorded(store, creation):
        jobs = {one["job_id"]: one for one in creation.created_job_rows(store)}
        requests = {one["job_id"]: dict(one) for one in store._connection.execute("SELECT * FROM creation_requests")}
        operations = [one["operation_id"] for one in store._connection.execute(
            "SELECT operation_id FROM operations WHERE kind = ? ORDER BY operation_id", (creation.CREATE_KIND,))]
        stages = {}
        for one in store._connection.execute("SELECT job_id, kind, work_id FROM stages"):
            stages.setdefault(one["job_id"], {})[one["kind"]] = one["work_id"]
        return SimpleNamespace(jobs=jobs, requests=requests, operations=operations, stages=stages)

    def diagnosis(self):
        """Why nothing was dispatched, in the store's own words."""
        from baton_v12.job_manager import JobStore

        store = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="reader-1",
                              clock=job_manager._utc_clock())
        try:
            said = {"vectors": self.engine.vectors[-4:], "composed": SERVING.get("composed")}
            for table in ("stages", "deferrals", "episodes"):
                said[table] = [dict(one) for one in store._connection.execute(f"SELECT * FROM {table}")]
            return "nothing was dispatched: " + json.dumps(said, default=str)[:6000]
        finally:
            store.close()

    def generated(self, job_id):
        from baton_v12.job_manager import creation

        return creation.generated_work_id(self.owned["authority_uuid"], job_id)

    def started(self, profile=None):
        """The real manager composition over the configuration as it is now (PROFILE: the checkpoint profile, else
        this case's own), opened and closed once; the Job and control stores it composed over stay open."""
        from baton_v12.job_manager import JobStore
        from tests.tools.test_single_worker import Engine

        jobs = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="manager-1",
                             clock=job_manager._utc_clock())
        self.addCleanup(jobs.close)
        control = ControlStore.open(self.owned["control_store"], incarnation="manager-1", clock=job_manager._utc_clock())
        self.addCleanup(control.close)
        composed = stage_execution.operations_from(self.configuration(), jobs, control, engine_run=Engine(),
            credential_provider=lambda provider, reference: "a-secret", clock=job_manager._utc_clock(),
            checkout=self.checkout, checkpoint_profile=profile if profile is not None else self.profile)
        composed.close()
        return jobs, control


class TwoJobsAreSubmittedToOneServingManager(ServingCase):
    """Contract cases 1 to 4, 7, 8, 10 and 15, in one served run."""

    def test_omitted_worker_creates_project_pool_job(self):
        self.pool(two_codex=True)

        def operator():
            answer = self.command("pool-worker", "Use an available project worker.")
            self.assertEqual(answer.code, 0, answer.err)
            self.assertEqual(self.command("pool-worker", "Use an available project worker.").said, answer.said)
            self.assertIn(answer.said['job_id'], self.recorded().jobs)

        self.serve(operator)

    def test_selected_codex_workers_overlap_with_distinct_credentials(self):
        from tests.tools.test_stage_execution import _ConcurrentEngine
        self.pool(two_codex=True)
        self.engine = SERVING["engine"] = _ConcurrentEngine()
        requests = []
        def provide(provider, reference):
            requests.append((provider, reference))
            return ("synthetic-" + reference).encode()
        SERVING["credential_provider"] = provide
        def operator():
            commands = [("capacity-" + suffix, "Independent coding task " + suffix,
                         "--implementation-worker", "impl-" + suffix) for suffix in ("a", "b")]
            answers = self.together(*commands)
            for command, answer in zip(commands, answers):
                self.assertEqual(answer.code, 0, answer.err)
                self.assertEqual(answer.said["binding"]["source_worker_id"], command[-1])
                self.assertEqual(self.command(*command).out, answer.out)
            changed = self.command(*commands[0][:-1], "impl-b")
            self.assertNotEqual(changed.code, 0)
            self.assertIn("DIFFERENT", changed.err)
            deadline = time.monotonic() + 30
            while sum(record["running"] for record in self.engine.records.values()) < 2:
                if time.monotonic() > deadline:
                    self.fail(self.diagnosis())
                time.sleep(0.1)
            from concurrent.futures import ThreadPoolExecutor
            from baton_v12.worker_manager import launch
            from codex_agent import CodexAgent

            both_inside_provider = threading.Barrier(2, timeout=10)

            def run_provider(record):
                mounts = {m["Destination"]: Path(m["Source"]) for m in record["mounts"]}
                home = mounts["/run/baton/provider-home"]
                identity = json.loads((home.parent / "record.json").read_bytes())["identity"]
                worker = identity["worker_id"]
                self.assertEqual(identity["job_id"], fixture_job_id("job-capacity-" + worker[-1]))
                agent = CodexAgent()
                agent._seen = launch.payload_of(json.loads(mounts[launch.LAUNCH_TARGET].read_bytes()))
                scratch = Path(self.root, "scratch-" + worker)
                scratch.mkdir(mode=0o700)
                # Translate this container's retained-home mount into the fixture
                # (05J: the temp root is proved apart from it, so ephemera too).
                with mock.patch.object(agent, "_retained_home", return_value=str(home)):
                    _, roots = agent._new_ephemera(str(scratch), "provider")
                    environment = agent._closed_environment(home=str(home), roots=roots, scratch=str(scratch))
                argv = agent.provider_argv("Implement " + identity["job_id"])
                self.assertEqual(argv[0:2], ["codex", "exec"])
                self.assertEqual(argv[-5:], ["--model", "gpt-6-astra", "-c", 'model_reasoning_effort="medium"',
                                             "Implement " + identity["job_id"]])
                both_inside_provider.wait()
                return worker, (Path(environment["CODEX_HOME"]) / "auth.json").read_bytes()

            with ThreadPoolExecutor(max_workers=2) as providers:
                self.assertEqual(dict(providers.map(run_provider, list(self.engine.records.values()))),
                                 {"impl-a": b"synthetic-impl-a", "impl-b": b"synthetic-impl-b"})
        self.serve(operator)
        self.assertCountEqual(requests, [("operator-file", "impl-a"), ("operator-file", "impl-b")])
        self.assertEqual(len(self.engine.starts), 2)
        self.assertEqual(len(self.engine.records), 2)
        self.assertEqual(sum(v[1] == "start" for v in self.engine.vectors), 2)

    def test_two_independent_jobs_a_replay_a_changed_intent_and_a_refusal(self):
        from tests.tools.test_stage_execution import _ConcurrentEngine
        self.pool()
        # 084L4 (owner Round 12): both workers may produce, so two Jobs code at once on an engine holding several.
        self.engine = SERVING["engine"] = _ConcurrentEngine()
        seen = {}

        def operator():
            seen["guard"] = workspaces._HELD_GUARDS[os.path.realpath(self.place)]
            # 1, 2 and 8: two independent submissions, racing from two processes.
            seen["one"], seen["two"] = self.together(("serve-one", "The first served task."),
                                                     ("serve-two", "The second served task."))
            # 3: the first one again, exactly.
            seen["again"] = self.command("serve-one", "The first served task.")
            # 4: the first one's identity with another statement.
            seen["changed"] = self.command("serve-one", "A different task under the same name.")
            # 7: a request this deployment cannot perform -- a route no
            #    configured implementation worker handles.
            seen["refused"] = self.command("serve-three", "The third served task.", "--route", "baton.impl")
            seen["after_refusal"] = self.recorded().requests[fixture_job_id("job-serve-three")]
            # Changed intent needs a new UUID, including after refusal.
            seen["changed_route"] = self.command("serve-three", "The third served task.")
            seen["repaired"] = self.command("serve-four", "The third served task.")
            # 10: the manager serves what it created, with no restart.
            limit = time.monotonic() + 60
            while len(self.engine.starts) < 2:
                self.assertLess(time.monotonic(), limit, self.diagnosis())
                time.sleep(0.1)
            seen["guard_after"] = workspaces._HELD_GUARDS.get(os.path.realpath(self.place))
            seen["holders"] = workspaces.holders_of(self.place)

        report = self.serve(operator)
        one, two, again = seen["one"], seen["two"], seen["again"]
        for answer, job_id in ((one, fixture_job_id("job-serve-one")), (two, fixture_job_id("job-serve-two")), (seen["repaired"], fixture_job_id("job-serve-four"))):
            self.assertEqual(answer.code, 0, answer.err)
            self.assertEqual(answer.said["job_id"], job_id)
            self.assertEqual(answer.said["binding"]["job_work_id"], self.generated(job_id))
            self.assertLess(answer.seconds, 30)
        # DISTINCT WORK BINDINGS, each made once and open.
        works = {one.said["binding"]["job_work_id"], two.said["binding"]["job_work_id"],
                 seen["repaired"].said["binding"]["job_work_id"]}
        self.assertEqual(len(works), 3)
        for work_id, (projected, made) in self.works(*works).items():
            self.assertIsNotNone(made, work_id)
            self.assertEqual(projected["status"], "open")
        self.assertEqual(one.said["work"]["state"], "created")
        self.assertEqual(two.said["work"]["state"], "created")
        # THE REPLAY IS THE RECORDED ANSWER, byte for byte, and made nothing.
        self.assertEqual(again.code, 0, again.err)
        self.assertEqual(again.out, one.out)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), sorted(fixture_job_id("job-serve-" + suffix) for suffix in ("one", "two", "three", "four")))
        self.assertEqual(held.jobs[fixture_job_id("job-serve-three")]["state"], "intended")
        self.assertNotIn(fixture_job_id("job-serve-three"), held.stages)
        self.assertEqual(len(held.operations), 3, held.operations)
        self.assertEqual({job: row["state"] for job, row in held.requests.items()},
                         dict(dict.fromkeys(held.jobs, "created"), **{fixture_job_id("job-serve-three"): "refused"}))
        self.assertEqual(held.requests[fixture_job_id("job-serve-one")]["attempts"], 1)
        # A CHANGED INTENT IS REFUSED BY THE COMMAND and recorded nowhere.
        self.assertNotEqual(seen["changed"].code, 0)
        self.assertIn("DIFFERENT", seen["changed"].err)
        self.assertEqual(seen["changed"].out, "")
        # THE MANAGER'S REFUSAL IS THE COMMAND'S ANSWER, and it kept serving.
        self.assertNotEqual(seen["refused"].code, 0)
        self.assertIn("baton.impl", seen["refused"].err)
        self.assertIn("the serving manager refused creation request", seen["refused"].err)
        self.assertEqual(seen["after_refusal"]["state"], "refused")
        self.assertEqual(held.requests[fixture_job_id("job-serve-three")]["attempts"], 1)
        self.assertNotEqual(seen["changed_route"].code, 0)
        self.assertIn("DIFFERENT", seen["changed_route"].err)
        # EACH JOB'S STAGES ARE ON ITS OWN WORK, and the binding says so.
        for job_id in held.stages:
            self.assertEqual(set(held.stages[job_id].values()), {self.generated(job_id)}, job_id)
            self.assertEqual(self.bindings()[job_id]["job_work_id"], self.generated(job_id))
        # THE SOLE MANAGER NEVER GAVE UP ITS INSTANCE: the guard object it
        # took at start is the one it holds after adopting three Jobs, and a
        # released guard is a new object.
        self.assertIs(seen["guard_after"], seen["guard"])
        self.assertGreaterEqual(seen["holders"], 1)
        # ...AND IT ADOPTED THEM IN THIS PROCESS: composed once idle, then
        # again only when a Job was created (never for the refusal alone).
        self.assertGreaterEqual(SERVING["composed"], 2)
        self.assertLessEqual(SERVING["composed"], 4)
        # 084L4 (owner Round 12): TWO WORKERS, EACH MAY PRODUCE, SO TWO JOBS RUN AND THE THIRD QUEUES.
        self.assertEqual(len(self.engine.starts), 2, self.engine.vectors)
        self.assertIn("acts", report)
        # 11: BOTH JOBS IN THE OPERATOR'S TERMINAL VIEW, from the document the
        # publisher's own `status --observe` command writes, read by the TUI's
        # own bounded reader.
        from tools import job_tui

        said = io.StringIO()
        self.assertEqual(job_manager.main(
            ["--store", self.owned["job_store"], "--incarnation", "v12-stack-publisher", "--authority-uuid", self.owned["authority_uuid"],
             "status", "--control", self.owned["control_store"], "--observe", FACTORY.replace(":factory", ":observing")], stream=said), 0)
        status = os.path.join(self.root, "status.json")
        Path(status).write_text(said.getvalue())
        session = job_tui.Session(job_tui.source_from(status))
        from tests.tools.test_job_tui import read as read_session
        read_session(session)
        painted = "\n".join(session.frame(30, 140).lines)
        for name in ("serve-one", "serve-two", "serve-four"):
            self.assertIn(name, painted)
        shown = {one["job_id"]: one for one in json.loads(said.getvalue())["jobs"]}
        self.assertEqual(set(shown), set(held.stages))
        states = sorted(stage["state"] for job in shown.values() for stage in job["stages"] if stage["kind"] == "implementation")
        self.assertEqual(states, ["queued", "waiting", "waiting"], shown)


class AdmissionDrainServing(ServingCase):
    def test_stopped_submission_drained_restart_and_one_first_dispatch(self):
        from baton_v12.job_manager import JobStore
        from tools import admission_control, instance
        self.pool()
        selector = instance.layout(self.state)['instance']
        # Submit through the normal client API while the Scheduler is stopped.
        first = self.command('queued-one', 'Queued while stopped')
        self.assertEqual(first.code, 0, first.err)
        job_id = fixture_job_id('job-queued-one')
        self.assertEqual(first.said['job_id'], job_id)
        # The returned Job ID is durably stored and immediately readable.
        held = self.recorded()
        self.assertIn(job_id, held.jobs)
        self.assertIn(job_id, held.stages)
        self.assertEqual(held.requests[job_id]['state'], 'created')
        # Drain, still stopped; the exact retry returns the same identity.
        out = io.StringIO()
        self.assertEqual(admission_control.main(['drain-admissions', '--instance', selector,
            '--request-id', 'drain-stopped', '--reason', 'maintenance'], stream=out), 0, out.getvalue())
        again = self.command('queued-one', 'Queued while stopped')
        self.assertEqual(again.code, 0, again.err)
        self.assertEqual(again.out, first.out)

        def allocations():
            with JobStore.open_readonly(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                        incarnation='observer-1', clock=job_manager._utc_clock()) as jobs:
                return [dict(one) for one in jobs._connection.execute('SELECT * FROM stage_allocations')]

        def wait_for(predicate, message):
            deadline = time.monotonic() + 30
            while not predicate():
                self.assertLess(time.monotonic(), deadline, message)
                time.sleep(0.05)

        from tests.tools.test_single_worker import launching

        def operator():
            # Restarted (serving) while drained: the Job reads QUEUED with
            # zero attempts and the sweep performs no first dispatch.
            said = io.StringIO()
            self.assertEqual(job_manager.main(
                ['--store', self.owned['job_store'], '--incarnation', 'v12-stack-publisher',
                 '--authority-uuid', self.owned['authority_uuid'], 'status',
                 '--control', self.owned['control_store'],
                 '--observe', FACTORY.replace(':factory', ':observing')], stream=said), 0)
            shown = {one['job_id']: one for one in json.loads(said.getvalue())['jobs']}
            self.assertEqual([stage['state'] for stage in shown[job_id]['stages']
                              if stage['kind'] == 'implementation'], ['queued'])
            time.sleep(2.5)  # across at least one full sweep interval
            self.assertEqual(allocations(), [])
            self.assertFalse(any(launching(one) for one in self.engine.vectors))
            # Resume: the level-triggered sweep dispatches the queued Job
            # exactly once.
            said = io.StringIO()
            self.assertEqual(admission_control.main(['resume-admissions', '--instance', selector,
                '--request-id', 'resume-serving', '--epoch', '1'], stream=said), 0, said.getvalue())
            wait_for(lambda: any(launching(one) for one in self.engine.vectors),
                     'the queued Job never dispatched after resume')
            self.assertEqual(sum(launching(one) for one in self.engine.vectors), 1)
            self.assertEqual(len(allocations()), 1)
            # The retry after dispatch still answers the original receipt.
            final = self.command('queued-one', 'Queued while stopped')
            self.assertEqual(final.code, 0, final.err)
            self.assertEqual(final.out, first.out)

        self.serve(operator)
        self.assertEqual(sum(launching(one) for one in self.engine.vectors), 1, self.engine.vectors)


class OneRequestCannotStopTheManager(ServingCase):
    """A creation that faults is answered and the manager keeps serving."""

    def test_an_unexpected_fault_is_answered_and_the_next_request_is_served(self):
        from tools import creation_ports

        self.pool()
        seen = {}
        genuine = creation_ports.DeploymentDerivation.derived

        def faulting(port, selection=None):
            if selection is not None and selection["job_id"] == fixture_job_id("job-fault-one"):
                raise RuntimeError("an owner port broke")
            return genuine(port, selection=selection) if selection is not None else genuine(port)

        def operator():
            seen["fault"] = self.command("fault-one", "The task whose creation faults.")
            seen["next"] = self.command("fault-two", "The task after it.")

        with mock.patch.object(creation_ports.DeploymentDerivation, "derived", faulting):
            self.serve(operator)
        self.assertNotEqual(seen["fault"].code, 0)
        self.assertIn("unexpected fault (RuntimeError: an owner port broke)", seen["fault"].err)
        self.assertIn("run the same command again", seen["fault"].err)
        self.assertEqual(seen["next"].code, 0, seen["next"].err)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-fault-two")])
        self.assertEqual({job: row["state"] for job, row in held.requests.items()},
                         {fixture_job_id("job-fault-one"): "refused", fixture_job_id("job-fault-two"): "created"})


class TheDelayedPath(ServingCase):
    """Contract cases 5, 6, 13 and 14: the manager has not answered yet."""

    def held_elsewhere(self):
        """The instance guard, held by this process and performing nothing:
        a manager that is alive and has not reached the request."""
        control = ControlStore.open(self.owned["control_store"], incarnation="manager-1", clock=job_manager._utc_clock())
        self.addCleanup(control.close)
        guard = workspaces.hold_manager_instance(control, self.place)
        self.addCleanup(guard.release)
        return guard

    def test_pending_is_reported_then_recovered_without_a_second_job_or_work(self):
        self.pool()
        guard = self.held_elsewhere()
        # 13: THE WAIT EXPIRES. Exit 3, the request identity, nothing created.
        waited = self.command("late-one", "The delayed task.", "--wait-seconds", "1")
        self.assertEqual(waited.code, job_manager.PENDING_EXIT, waited.err)
        self.assertEqual(waited.said["state"], "pending")
        self.assertEqual(waited.said["job_id"], fixture_job_id("job-late-one"))
        self.assertGreaterEqual(waited.said["waited_seconds"], 1)
        request_id = waited.said["request_id"]
        # 14: --no-wait returns once the request is durable, and a repeat of
        #     either spelling finds the SAME request.
        immediate = self.command("late-one", "The delayed task.", "--no-wait")
        self.assertEqual(immediate.code, 0, immediate.err)
        self.assertEqual(immediate.said["state"], "pending")
        self.assertEqual(immediate.said["request_id"], request_id)
        self.assertEqual(immediate.said["recorded_at"], waited.said["recorded_at"])
        held = self.recorded()
        self.assertEqual(held.jobs, {})
        self.assertEqual(held.operations, [])
        self.assertEqual(held.requests[fixture_job_id("job-late-one")]["state"], "pending")
        self.assertEqual(held.requests[fixture_job_id("job-late-one")]["attempts"], 1)
        late = self.generated(fixture_job_id("job-late-one"))
        self.assertEqual(self.works(late)[late], (None, None))
        self.assertEqual(self.bindings(), {})
        # 5: THE MANAGER REACHES IT -- here by starting, with the request
        #    already recorded -- and the same command now reads the receipt.
        seen = {}

        def operator():
            seen["answer"] = self.command("late-one", "The delayed task.")
            seen["again"] = self.command("late-one", "The delayed task.", "--no-wait")

        self.serve(operator)
        guard.release()
        self.assertEqual(seen["answer"].code, 0, seen["answer"].err)
        self.assertEqual(seen["answer"].said["job_id"], fixture_job_id("job-late-one"))
        self.assertEqual(seen["again"].out, seen["answer"].out)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-late-one")])
        self.assertEqual(len(held.operations), 1)
        self.assertEqual(held.requests[fixture_job_id("job-late-one")]["request_id"], request_id)
        self.assertEqual(held.requests[fixture_job_id("job-late-one")]["state"], "created")
        self.assertEqual(held.requests[fixture_job_id("job-late-one")]["attempts"], 1)
        self.assertIsNotNone(self.works(late)[late][1])

    def test_a_manager_that_dies_between_creating_and_answering_answers_once(self):
        from baton_v12.job_manager import creation_requests

        self.pool()
        guard = self.held_elsewhere()
        self.assertEqual(self.command("crash-one", "The interrupted task.", "--no-wait").code, 0)
        guard.release()

        class Died(Exception):
            pass

        def dying(*arguments, **named):
            raise Died("the manager stopped after creating and before answering")

        # 6: created, and the answer never written.
        with mock.patch.object(creation_requests, "settle", dying):
            self.serve(expect=Died)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-crash-one")])
        self.assertEqual(held.requests[fixture_job_id("job-crash-one")]["state"], "pending")
        # The next manager finds the request, replays the creation and answers.
        seen = {}

        def operator():
            seen["answer"] = self.command("crash-one", "The interrupted task.")
            # A replay can read the created Job before the manager repairs its request row.
            deadline = time.monotonic() + 30
            while self.recorded().requests[fixture_job_id("job-crash-one")]["state"] == "pending":
                self.assertLess(time.monotonic(), deadline, "the manager never settled the interrupted request")
                time.sleep(0.02)

        self.serve(operator)
        self.assertEqual(seen["answer"].code, 0, seen["answer"].err)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-crash-one")])
        self.assertEqual(len(held.operations), 1)
        self.assertEqual(held.requests[fixture_job_id("job-crash-one")]["state"], "created")
        self.assertEqual(held.requests[fixture_job_id("job-crash-one")]["attempts"], 1)


class OneIntentPerJobOnBothPaths(ServingCase):
    """W386365 review R1 (review-2026-11-26T06-18-51Z), the reviewer's probe
    `evidence/review-codex-386369/probe_pending_owner.py` made a case.

    A request recorded for a serving manager reserves its Job identity. When
    that manager stops before answering, a DIFFERENT request under the same
    Job must be refused before anything is created, and the original request
    must still recover exactly one Job and one Work, answering with one
    receipt on every path afterwards.
    """

    def test_a_changed_intent_is_refused_after_the_manager_stops_and_the_first_recovers(self):
        self.pool()
        guard = TheDelayedPath.held_elsewhere(self)
        first = self.command("race", "First request", "--no-wait")
        self.assertEqual((first.code, first.said["state"]), (0, "pending"), first.err)
        guard.release()
        # B, with no manager serving: refused at the intent, before any effect.
        changed = self.command("race", "Different request")
        self.assertNotEqual(changed.code, 0)
        self.assertIn("DIFFERENT intent", changed.err)
        self.assertEqual(changed.out, "")
        held = self.recorded()
        self.assertEqual(held.jobs, {})
        self.assertEqual(held.operations, [])
        race = self.generated(fixture_job_id("job-race"))
        self.assertEqual(self.works(race)[race], (None, None))
        self.assertEqual(self.bindings(), {})
        self.assertEqual(held.requests[fixture_job_id("job-race")]["state"], "pending")
        # A again, with no manager serving: this command performs the request
        # that reserved the identity, and answers it.
        recovered = self.command("race", "First request")
        self.assertEqual(recovered.code, 0, recovered.err)
        self.assertEqual(recovered.said["job_id"], fixture_job_id("job-race"))
        self.assertEqual(recovered.said["binding"]["job_work_id"], race)
        self.assertIn("First request", json.dumps(recovered.said))
        again = self.command("race", "First request")
        self.assertEqual(again.out, recovered.out)
        # ACROSS A RESTART: a manager now serving answers the same receipt,
        # and B is still refused, now by the creation's own replay.
        seen = {}

        def operator():
            seen["served"] = self.command("race", "First request")
            seen["changed"] = self.command("race", "Different request")

        self.serve(operator)
        self.assertEqual(seen["served"].code, 0, seen["served"].err)
        self.assertEqual(seen["served"].out, recovered.out)
        self.assertNotEqual(seen["changed"].code, 0)
        self.assertIn("DIFFERENT request", seen["changed"].err)
        held = self.recorded()
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-race")])
        self.assertEqual(len(held.operations), 1)
        self.assertEqual((held.requests[fixture_job_id("job-race")]["state"], held.requests[fixture_job_id("job-race")]["attempts"]), ("created", 1))
        self.assertIsNotNone(self.works(race)[race][1])
        self.assertEqual(sorted(self.bindings()), [fixture_job_id("job-race")])

    def test_replay_cannot_replace_the_route_of_a_pending_request(self):
        self.pool()
        guard = TheDelayedPath.held_elsewhere(self)
        pending = self.command("route", "Routing", "--no-wait")
        self.assertEqual(pending.said["state"], "pending")
        guard.release()
        changed = self.command("route", "Routing", "--route", "baton.impl")
        self.assertNotEqual(changed.code, 0)
        self.assertEqual(self.recorded().requests[fixture_job_id("job-route")]["state"], "pending")
        resumed = self.command("route", "Routing")
        self.assertEqual(resumed.code, 0, resumed.err)

    def test_a_delayed_performer_cannot_create_after_its_request_is_replaced(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import creation_requests

        self.pool()
        perform = job_manager._performed

        def replace_before_guard(taken, store, control, held, place):
            creation_requests.settle(store, held, "refused", {
                "category": "refused", "code": "precondition", "message": "original attempt refused"})
            changed = dict(held["request"], task=dict(held["request"]["task"], statement="Replacement"))
            with self.assertRaisesRegex(ContractRefusal, "DIFFERENT intent"):
                creation_requests.record(store, changed, place)
            return perform(taken, store, control, held, place)

        with mock.patch.object(job_manager, "_performed", replace_before_guard):
            with self.assertRaisesRegex(ContractRefusal, "original attempt refused"):
                self.created(task="late", statement="First")
        self.assertFalse(self.recorded().jobs)
        self.assertFalse(self.bindings())
        self.assertEqual(self.works(self.generated(fixture_job_id("job-late")))[self.generated(fixture_job_id("job-late"))], (None, None))
        self.assertNotEqual(self.command("late", "Replacement").code, 0)
        self.assertEqual(self.command("late", "First").code, 0)

    def test_with_no_manager_the_command_records_its_intent_before_creating(self):
        """The stopped path reserves through the same row, so its creation
        is held by the identity a later serving request would meet."""
        self.pool()
        made = self.command("plain", "A task created with no manager serving.")
        self.assertEqual(made.code, 0, made.err)
        held = self.recorded()
        self.assertEqual(held.requests[fixture_job_id("job-plain")]["state"], "created")
        self.assertEqual(json.loads(held.requests[fixture_job_id("job-plain")]["answer"])["job_id"], fixture_job_id("job-plain"))
        self.assertEqual(sorted(held.jobs), [fixture_job_id("job-plain")])

    def test_a_creation_with_no_request_row_still_replays_and_still_refuses_a_change(self):
        """PRESERVED: every Job created before requests existed has no row."""
        from baton_v12.job_manager import JobStore

        self.pool()
        made = self.command("legacy", "A task created before requests existed.")
        self.assertEqual(made.code, 0, made.err)
        store = JobStore.open(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="legacy",
                              clock=job_manager._utc_clock())
        try:
            with store._connection:
                store._connection.execute("DELETE FROM creation_requests WHERE job_id = ?", (fixture_job_id("job-legacy"),))
        finally:
            store.close()
        again = self.command("legacy", "A task created before requests existed.")
        self.assertEqual(again.code, 0, again.err)
        self.assertEqual(again.out, made.out)
        self.assertNotIn(fixture_job_id("job-legacy"), self.recorded().requests)
        changed = self.command("legacy", "A changed task.")
        self.assertNotEqual(changed.code, 0)
        self.assertIn("DIFFERENT request", changed.err)
        self.assertNotIn(fixture_job_id("job-legacy"), self.recorded().requests)


if __name__ == "__main__":
    unittest.main()


class InstalledCodexReviewer(ServingCase):
    def test_installer_preserves_explicit_codex_review_selection(self):
        self.pool(two_codex=True, codex_review=True)
        configured = self.configuration()
        workers = {one["worker_id"]: one["deployment"] for one in configured["workers"]}
        producer, reviewer = workers["impl-a"], workers["review-a"]
        self.assertEqual(reviewer["launch_role"], "review")
        self.assertRegex(reviewer["profile_name"], "^codex-[0-9a-f]{64}$")  # W02W: named by content
        self.assertNotEqual(producer["profile_name"], reviewer["profile_name"])
        self.assertNotEqual(producer["profile_digest"], reviewer["profile_digest"])
        self.assertNotEqual(producer["participant"], reviewer["participant"])
        self.assertNotEqual(producer["credential_profile"], reviewer["credential_profile"])
        self.assertEqual(reviewer["provider_contract"]["selection"]["provider"], "codex")
        self.assertEqual(reviewer["provider_contract"]["adapter"]["entrypoint"], ["python3", "/opt/baton/codex_entry.py"])
        self.assertEqual(self.engine.starts, [])  # Configuration selects no live Job.


class AddingOrRemovingASubscription(ServingCase):
    """W02W: adding or removing a worker (a subscription) is trivial and safe.

    Field incident: two Claude workers composed by `pool compose-worker` for a
    second account were named `claude-fresh-implementation`, a name this
    instance had already certified under another digest, and the manager
    refused at start. Composition now names every runtime profile by content,
    and `pool check` / `bootstrap` refuse a colliding or stranding pool change
    before anything changes. Real installer, stores and composition; the engine
    and `git` are deterministic stand-ins and no provider is reached.
    """

    CLAUDE = dict(provider="claude", requested_model="claude-fable-5", reported_identity="claude-fable-5", cli_build="2.1.247", reasoning_level="medium")

    def instance(self):
        from tests.job_manager.test_review_driver import Profile

        self.profile = Profile()
        self.common = dict(jobs=[], line_declared_base=self.BASE, canonical_target_id=self.BASE, checkpoint_profile=self.profile.name)
        self.bootstrapped(self.document(workers=[], **self.common), *test_connected_creation.test_bootstrap.placing(self.state), "--distro", self.stand_in_runtime())
        self.owned = instance_identity(self.state)
        with ControlStore.open(self.owned["control_store"], incarnation="manager-0", clock=lambda: "2026-09-02T00:00:00.000Z"):
            pass
        self.before = self.configuration()
        self.task = os.path.join(self.state, "state", "task", "installed-task.json")
        os.makedirs(os.path.dirname(self.task), exist_ok=True)
        held = json.loads(Path(self.config["task_document"]).read_bytes())
        held["task_id"] = "installed-task"
        Path(self.task).write_bytes(json.dumps(held, sort_keys=True).encode())
        self.record_path = "work/records/2026/08/finding-v12-work-tags/findings/finding-v12-work-label-protocol-cli"
        record = Path(self.checkout, self.record_path)
        record.mkdir(parents=True, exist_ok=True)
        (record / "FINDING.md").write_text("# Finding\n")
        (record / "PLAN.md").write_text("# Plan\n")

    def subscribed(self, worker_id, role, participant, reference="w202663-development", **bounds):
        from baton_v12.worker_manager import source_boundary
        from tools import pool

        return pool.composed(self.before, template_version=pool.TEMPLATE_VERSION, worker_id=worker_id, role=role, participant=participant,
            image_reference="baton-v12-worker:test", image_digest=self.config["image_digest"], cli_build="2.1.247",
            network=self.config["network"], credential_sources=os.path.join(self.root, "credential-sources.json"),
            credentials=["claude=operator-file:" + reference], workspace_group=self.config["workspace_group"],
            task_document=self.task, record_path=self.record_path, checkout=self.checkout,
            verifier_layout=source_boundary.image_layout_marker(), provider_selection=dict(self.CLAUDE),
            **({"resource_bounds": bounds} if bounds else {}))["worker"]

    def configured(self, workers):
        carried = {name: self.before[name] for name in ("integration_target", "integration_workspace") if self.before.get(name)}
        self.bootstrapped(self.document(workers=workers, **self.common, **carried))

    def inputs(self, document):
        place = os.path.join(self.root, f"change-{len(os.listdir(self.root))}.json")
        Path(place).write_text(json.dumps(document))
        return place

    def attempt(self, place):
        """`pool check` and the repeat `bootstrap` over one input document."""
        from tools import pool

        checked, out = io.StringIO(), io.StringIO()
        try:
            check = pool.main(["check", "--inputs", place], stream=checked)
        except SystemExit as unparsed:  # a build without the verb
            check = unparsed.code
        with mock.patch.object(bootstrap, "_identity_of", lambda *a, **k: {}):
            code = bootstrap.main(["--inputs", place, "--repository-source", self.SOURCE], stream=out, runner=self.git)
        return SimpleNamespace(check=check, checked=checked.getvalue(), code=code, said=out.getvalue())

    def certified(self, name):
        from baton_v12.worker_manager.offers import certified_profile

        control = ControlStore.open_readonly(self.owned["control_store"], incarnation="reader", clock=job_manager._utc_clock())
        try:
            return certified_profile(control, "runtime", name)
        finally:
            control.close()

    def test_a_second_claude_implementer_is_certified_under_its_own_name(self):
        from baton_v12.contracts import digest

        self.instance()
        first = self.subscribed("impl-a", "implementation", "baton.impl-a")
        reviewer = self.subscribed("review-a", "review", "baton.reviewer")
        second = self.subscribed("impl-b", "implementation", "baton.impl-b", reference="claude-aggati",
                             cpu_millis=1000, memory_bytes=2 * 1024**3)
        names = [one["deployment"]["profile_name"] for one in (first, second)]
        self.assertNotEqual(names[0], names[1])
        for one in (first, reviewer, second):
            profile = one["deployment"]["provider_contract"]["runtime_profile"]
            self.assertEqual(one["deployment"]["profile_name"],
                             "claude-" + digest({k: v for k, v in profile.items() if k != "name"})[7:])
            self.assertEqual(one["deployment"]["profile_digest"], digest(profile))
        self.configured([first, reviewer])
        self.started()
        # THE SUBSCRIPTION IS ADDED to an instance whose manager already
        # certified the first worker's profile.
        place = self.inputs(dict(self.install_document(), workers=[first, reviewer, second]))
        answer = self.attempt(place)
        self.assertEqual(answer.check, 0, answer.checked)
        self.assertEqual(answer.code, 0, answer.said)
        self.started()
        for one in (first, second):
            self.assertEqual(self.certified(one["deployment"]["profile_name"]), one["deployment"]["profile_digest"])

    def test_a_colliding_configuration_is_refused_before_anything_changes(self):
        from baton_v12.contracts import digest
        from baton_v12.worker_manager import certify_profile

        self.instance()
        self.configured([self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer")])
        # WHAT THE FIELD INSTANCE HELD: the fixed name certified earlier
        # under another digest, through the manager's own certification.
        control = ControlStore.open(self.owned["control_store"], incarnation="manager-1", clock=job_manager._utc_clock())
        certify_profile(control, "runtime", "claude-fresh-implementation", digest({"an": "earlier profile"}))
        control.close()
        # AND A WORKER COMPOSED BY THE EARLIER BUILD under that fixed name.
        added = self.subscribed("impl-b", "implementation", "baton.impl-b", reference="claude-aggati", cpu_millis=1000, memory_bytes=2 * 1024**3)
        deployment = added["deployment"]
        profile = dict(deployment["provider_contract"]["runtime_profile"], name="claude-fresh-implementation")
        manifest = dict(deployment["input_manifest"], runtime_profile_digest=digest(profile))
        del manifest["manifest_digest"]
        manifest["manifest_digest"] = digest(manifest)
        deployment.update(profile_name=profile["name"], profile_digest=digest(profile), input_manifest=manifest,
                          provider_contract=dict(deployment["provider_contract"], runtime_profile=profile))
        document = self.install_document()
        place = self.inputs(dict(document, workers=document["workers"] + [added]))
        configuration = Path(self.state, "deployment.json").read_bytes()
        kept = Path(self.state, "install-inputs.json").read_bytes()
        answer = self.attempt(place)
        self.assertEqual(answer.code, 2, answer.said)
        self.assertEqual(answer.check, 2, answer.checked)
        for said in (answer.said, answer.checked):
            self.assertIn("'impl-b'", said)
            self.assertIn("'claude-fresh-implementation'", said)
        self.assertEqual(Path(self.state, "deployment.json").read_bytes(), configuration)
        self.assertEqual(Path(self.state, "install-inputs.json").read_bytes(), kept)
        self.assertFalse(os.path.exists(deployment["nominated_source"]))

    def test_an_unpinned_worker_is_removed_and_a_pinned_one_is_refused(self):
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.job_manager.store import job_signature

        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="pinned", statement="A Job whose review is bound.")
        self.assertEqual(code, 0, said)
        jobs, _ = self.started()  # a bound Job: the manager activates the pool
        job_id = json.loads(said)["job_id"]
        # THE LIVE JOB'S REVIEW ROLE IS BOUND TO review-b, by the scheduler's
        # own binding act (what its first review reservation records).
        stage = next(one for one in submission.stages_of(jobs, job_id) if one["kind"] == "review")
        pinned = next(one for one in scheduler.pool_workers(jobs) if one["worker_id"] == "review-b")
        jobs.transact("fixture.bind:" + job_id, "fixture.bind", job_signature("fixture.bind", {"job_id": job_id}),
                      lambda connection: scheduler.bind_role(connection, stage, pinned, jobs._now()) or {})
        document = dict(self.install_document(), pool_generation=2)
        configuration = Path(self.state, "deployment.json").read_bytes()
        refused = self.attempt(self.inputs(dict(document, workers=[w for w in document["workers"] if w["worker_id"] != "review-b"])))
        self.assertEqual(refused.code, 2, refused.said)
        self.assertEqual(refused.check, 2, refused.checked)
        for text in (refused.said, refused.checked):
            self.assertIn("'review-b' cannot be removed", text)
            self.assertIn(job_id + "/review", text)
        self.assertEqual(Path(self.state, "deployment.json").read_bytes(), configuration)
        removed = self.attempt(self.inputs(dict(document, workers=[w for w in document["workers"] if w["worker_id"] != "review-a"])))
        self.assertEqual(removed.check, 0, removed.checked)
        self.assertEqual(removed.code, 0, removed.said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-a", "review-b"])
        self.started()  # and the manager starts over the smaller pool

    def test_07U_a_pinned_worker_is_not_rebuilt_for_another_template(self):
        """07U (review r2 concern): a rebuild changes which template a worker's manifest binds (its
        role-instructions identity), so a worker a live Run is bound to is held as a removal is: refused,
        naming the Run, with nothing changed. Bound by the scheduler's own `bind_role` (as above)."""
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.job_manager.store import job_signature

        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="pinned", statement="A Job whose review is bound.")
        self.assertEqual(code, 0, said)
        jobs, _ = self.started()
        job_id = json.loads(said)["job_id"]
        stage = next(one for one in submission.stages_of(jobs, job_id) if one["kind"] == "review")
        pinned = next(one for one in scheduler.pool_workers(jobs) if one["worker_id"] == "review-b")
        jobs.transact("fixture.bind:" + job_id, "fixture.bind", job_signature("fixture.bind", {"job_id": job_id}),
                      lambda connection: scheduler.bind_role(connection, stage, pinned, jobs._now()) or {})
        document = dict(self.install_document(), pool_generation=2)
        configuration = Path(self.state, "deployment.json").read_bytes()

        def rebuilt(worker):
            if worker["worker_id"] != "review-b":
                return worker
            deployment = dict(worker["deployment"])
            deployment["input_manifest"] = dict(deployment["input_manifest"], role_instructions_digest="sha256:" + "4" * 64)
            return dict(worker, deployment=deployment)
        refused = self.attempt(self.inputs(dict(document, workers=[rebuilt(one) for one in document["workers"]])))
        self.assertEqual(refused.code, 2, refused.said)
        self.assertEqual(refused.check, 2, refused.checked)
        for text in (refused.said, refused.checked):
            self.assertIn("'review-b' cannot be rebuilt for another template: it is pinned by " + job_id + "/review", text)
        self.assertEqual(Path(self.state, "deployment.json").read_bytes(), configuration)

    # W02X (owner choice A): only LIVE Jobs and unreleased allocations pin a
    # worker. A terminal Job keeps naming its producer in its records and
    # binding, and no longer blocks that producer's removal.
    def two_implementers(self):
        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("impl-b", "implementation", "baton.impl-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="history", statement="A Job produced by impl-b.", implementation_worker="impl-b")
        self.assertEqual(code, 0, said)
        job_id = json.loads(said)["job_id"]
        jobs, control = self.started()
        self.assertEqual(self.bindings()[job_id]["source_worker_id"], "impl-b")
        return job_id, jobs, control

    def owner(self, *argv):
        from tools import instance

        out = io.StringIO()
        selector = instance.layout(self.state)["instance"]
        self.assertEqual(job_manager.main([*argv[:1], "--instance", selector, *argv[1:]], stream=out), 0, out.getvalue())
        return json.loads(out.getvalue())

    def closed(self, job_id):
        """The Job made terminal through the owner's own commands (take manual control, close)."""
        from baton_v12.authority import Authority
        from tools import instance
        from tools.manual_job import _owner_actor

        selector = instance.layout(self.state)["instance"]
        actor = _owner_actor(instance.read(selector), selector)
        with Authority.open(self.owned["authority_store"]) as authority:
            authority.grant_capability(actor["participant"], "close", scope=authority.project_work(self.bindings()[job_id]["job_work_id"])["scope"])
        self.owner("take-manual-control", "--job", job_id, "--request-id", "take-" + job_id)
        return self.owner("close-job", "--job", job_id, "--request-id", "close-" + job_id, "--comment", "Settled elsewhere.")

    def without(self, worker_id, **changes):
        document = dict(self.install_document(), pool_generation=2, **changes)
        return dict(document, workers=[w for w in document["workers"] if w["worker_id"] != worker_id])

    def test_an_implementer_used_only_by_terminal_jobs_is_removed_and_its_history_kept(self):
        from baton_v12.job_manager import submission
        from tools import job_viewer

        job_id, jobs, control = self.two_implementers()
        receipt = self.closed(job_id)
        self.assertIn(job_id, [one["job_id"] for one in self.install_document()["jobs"] if one["source_worker_id"] == "impl-b"])
        stages = submission.stages_of(jobs, job_id)
        removed = self.attempt(self.inputs(self.without("impl-b")))
        self.assertEqual(removed.check, 0, removed.checked)
        self.assertEqual(removed.code, 0, removed.said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-a", "review-a"])
        # THE HISTORY STAYS: the binding still names its producer, the stages are unchanged.
        self.assertEqual(self.bindings()[job_id]["source_worker_id"], "impl-b")
        jobs, control = self.started()
        self.assertEqual(submission.stages_of(jobs, job_id), stages)
        # AND STATUS (the operator's observed form), THE VIEWER AND
        # ARCHIVE/RESTORE STILL RENDER IT.
        document = self.observed_status()
        job = next(one for one in document["jobs"] if one["job_id"] == job_id)
        self.assertEqual(job["owner_closure"], receipt)
        out = io.StringIO()
        job_viewer.main(["--job", job_id], source=lambda: document, stream=out)
        self.assertIn("CLOSED", out.getvalue())
        # 03H: archiving is Job-level (tests.tools.test_terminal_job_archive); the closed Run stays visible history.
        self.assertFalse(next(one for one in self.observed_status()["jobs"] if one["job_id"] == job_id)["archived"])

    def cancelled(self, job_id):
        """07H: the Run cancelled through the installed dispatcher (`job cancel J --run R`); never admitted, so its
        shutdown completes at once and the Run is terminal (CANCELLED)."""
        import contextlib
        from baton_v12.authority import Authority
        from tools import instance, job_cancellation, stack_command

        selector = instance.layout(self.state)["instance"]
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            display = authority.work_display_id(self.bindings()[job_id]["job_work_id"])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(["job", "cancel", display, "--run", job_id, "--instance", selector, "--reason", "Not needed"])
        self.assertEqual(code, 0, err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            report = job_cancellation.execute("cancel-status", selector, job_id=job_id, clock=job_manager._utc_clock())
        self.assertEqual(report["cancellation"]["shutdown"], "complete")

    def remove_worker(self, worker_id):
        """07H: the installed `pool remove-worker W --instance I` (`pool.main`, its bootstrap repeat over the
        fixture's recorded Git stand-in); `(exit code, what it said)`."""
        import contextlib
        from uuid import uuid4
        from tools import instance, pool

        said = io.StringIO()
        with contextlib.redirect_stderr(said), mock.patch.object(bootstrap, "_identity_of", lambda *a, **k: {}):
            try:
                code = pool.main(["remove-worker", worker_id, "--instance", instance.layout(self.state)["instance"],
                                  "--request-id", str(uuid4())], stream=said, runner=self.git)
            except SystemExit as exit_:
                code = exit_.code
        return code, said.getvalue()

    def test_07h_a_producer_held_only_by_a_cancelled_run_is_removed_and_the_manager_starts(self):
        """07H (A4): a terminal Run -- here CANCELLED, not owner-closed -- pins no producer: neither pool check, the
        deployment preparation nor the manager start counts it."""
        job_id, _jobs, _control = self.two_implementers()
        code, said = self.remove_worker("impl-b")
        self.assertNotEqual(code, 0, said)
        self.assertIn(job_id, said)
        self.cancelled(job_id)
        code, said = self.remove_worker("impl-b")
        self.assertEqual(code, 0, said)
        self.assertIn("removed   impl-b", said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-a", "review-a"])
        self.assertEqual(self.bindings()[job_id]["source_worker_id"], "impl-b")  # history kept
        self.started()

    def test_07h_a_reviewer_pinned_only_by_a_cancelled_run_is_removed(self):
        """07H (A4): `worker W cannot be removed: it is pinned by R/review` no longer counts a terminal Run."""
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.job_manager.store import job_signature

        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="pinned", statement="A Job whose review is bound.")
        self.assertEqual(code, 0, said)
        jobs, _ = self.started()
        job_id = json.loads(said)["job_id"]
        stage = next(one for one in submission.stages_of(jobs, job_id) if one["kind"] == "review")
        pinned = next(one for one in scheduler.pool_workers(jobs) if one["worker_id"] == "review-b")
        jobs.transact("fixture.bind:" + job_id, "fixture.bind", job_signature("fixture.bind", {"job_id": job_id}),
                      lambda connection: scheduler.bind_role(connection, stage, pinned, jobs._now()) or {})
        code, said = self.remove_worker("review-b")
        self.assertNotEqual(code, 0, said)
        self.assertIn("'review-b' cannot be removed: it is pinned by " + job_id + "/review", said)
        self.cancelled(job_id)
        code, said = self.remove_worker("review-b")
        self.assertEqual(code, 0, said)
        self.assertEqual([one["worker_id"] for one in self.configuration()["workers"]], ["impl-a", "review-a"])
        # A4 (review r1 concern): the manager's pool activation does not count the cancelled Run's binding either.
        self.started()

    def test_07h_a_recomposition_pinned_only_by_a_cancelled_run_passes_pool_check_and_applies(self):
        """07H (A4, review r1): `pool check --inputs` on a profile change no longer counts a cancelled Run's binding
        (bootstrap `recomposed_pins` / `admission_drain`); the repeat applies and the manager starts."""
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.job_manager.store import job_signature

        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="recomposed", statement="A Job whose review is bound.")
        self.assertEqual(code, 0, said)
        jobs, _ = self.started()
        job_id = json.loads(said)["job_id"]
        stage = next(one for one in submission.stages_of(jobs, job_id) if one["kind"] == "review")
        pinned = next(one for one in scheduler.pool_workers(jobs) if one["worker_id"] == "review-b")
        jobs.transact("fixture.bind:" + job_id, "fixture.bind", job_signature("fixture.bind", {"job_id": job_id}),
                      lambda connection: scheduler.bind_role(connection, stage, pinned, jobs._now()) or {})
        recomposed = self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati", cpu_millis=1000, memory_bytes=2 * 1024**3)
        document = dict(self.install_document(), pool_generation=2)
        document["workers"] = [recomposed if w["worker_id"] == "review-b" else w for w in document["workers"]]
        inputs = self.inputs(document)
        refused = self.attempt(inputs)
        self.assertEqual((refused.check, refused.code), (2, 2), refused.checked)
        self.assertIn("'review-b' cannot be recomposed", refused.checked)
        self.cancelled(job_id)
        applied = self.attempt(inputs)
        self.assertEqual(applied.check, 0, applied.checked)
        self.assertEqual(applied.code, 0, applied.said)
        self.started()

    def observed_status(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {stage_execution.CONFIG_ENV: os.path.join(self.state, "deployment.json")}):
            self.assertEqual(job_manager.main(["--store", self.owned["job_store"], "--incarnation", "status",
                "--authority-uuid", self.owned["authority_uuid"], "status", "--control", self.owned["control_store"],
                "--observe", "tools.stage_execution:observing_factory"], stream=out), 0)
        return json.loads(out.getvalue())

    def test_a_new_job_after_removal_never_inherits_the_removed_producer(self):
        """02X review round 1: with no `implementation_worker`, a creation
        derived its producer from the FIRST install Job -- here the terminal
        one naming the removed `impl-b`."""
        job_id, _jobs, _control = self.two_implementers()
        self.assertEqual(self.install_document()["jobs"][0]["job_id"], job_id)
        self.closed(job_id)
        removed = self.attempt(self.inputs(self.without("impl-b")))
        self.assertEqual(removed.code, 0, removed.said)
        kept = Path(self.state, "install-inputs.json").read_bytes()
        try:
            code, said = self.created(task="after-removal", statement="A Job created after impl-b left.")
        except bootstrap.BootstrapRefusal as refusal:
            code, said = 2, str(refusal)
        if code != 0:  # a refused creation leaves no published install entry behind
            self.assertEqual(Path(self.state, "install-inputs.json").read_bytes(), kept, said)
        self.assertEqual(code, 0, said)
        created = json.loads(said)["job_id"]
        self.assertEqual(self.bindings()[created]["source_worker_id"], "impl-a")
        self.assertEqual(self.bindings()[job_id]["source_worker_id"], "impl-b")
        self.assertEqual(self.attempt(self.inputs(dict(self.install_document(), pool_generation=3))).check, 0)

    def test_a_live_job_still_pins_its_implementer_by_name(self):
        job_id, _jobs, _control = self.two_implementers()
        configuration = Path(self.state, "deployment.json").read_bytes()
        refused = self.attempt(self.inputs(self.without("impl-b")))
        self.assertEqual(refused.code, 2, refused.said)
        self.assertEqual(refused.check, 2, refused.checked)
        for text in (refused.said, refused.checked):
            self.assertIn("'impl-b'", text)
            self.assertIn(job_id, text)
            self.assertIn("the Job is not terminal", text)
        self.assertEqual(Path(self.state, "deployment.json").read_bytes(), configuration)
        # AND THE MANAGER REFUSES A CONFIGURATION THAT STRANDS IT ANYWAY.
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import JobStore
        held = dict(json.loads(configuration), workers=[w for w in json.loads(configuration)["workers"] if w["worker_id"] != "impl-b"])
        with JobStore.open_readonly(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"], incarnation="reader",
                                    clock=job_manager._utc_clock()) as jobs, \
                ControlStore.open_readonly(self.owned["control_store"], incarnation="reader", clock=job_manager._utc_clock()) as control:
            with self.assertRaisesRegex(ContractRefusal, "not terminal"):
                stage_execution.operations_from(held, jobs, control, checkout=self.checkout, checkpoint_profile=self.profile)

    def test_a_recomposition_whose_live_stage_needs_the_old_profile_is_refused_before_anything_changes(self):
        from baton_v12.job_manager import scheduler, submission
        from baton_v12.job_manager.store import job_signature

        self.instance()
        workers = [self.subscribed("impl-a", "implementation", "baton.impl-a"), self.subscribed("review-a", "review", "baton.reviewer"),
                   self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati")]
        self.configured(workers)
        self.register_creation_project()
        code, said = self.created(task="recomposed", statement="A Job whose review is bound.")
        self.assertEqual(code, 0, said)
        jobs, _ = self.started()
        job_id = json.loads(said)["job_id"]
        stage = next(one for one in submission.stages_of(jobs, job_id) if one["kind"] == "review")
        pinned = next(one for one in scheduler.pool_workers(jobs) if one["worker_id"] == "review-b")
        jobs.transact("fixture.bind:" + job_id, "fixture.bind", job_signature("fixture.bind", {"job_id": job_id}),
                      lambda connection: scheduler.bind_role(connection, stage, pinned, jobs._now()) or {})
        recomposed = self.subscribed("review-b", "review", "baton.reviewer-b", reference="claude-aggati", cpu_millis=1000, memory_bytes=2 * 1024**3)
        self.assertNotEqual(recomposed["deployment"]["profile_name"], pinned["profile_name"])
        document = dict(self.install_document(), pool_generation=2)
        document["workers"] = [recomposed if w["worker_id"] == "review-b" else w for w in document["workers"]]
        configuration = Path(self.state, "deployment.json").read_bytes()
        kept = Path(self.state, "install-inputs.json").read_bytes()
        refused = self.attempt(self.inputs(document))
        self.assertEqual(refused.check, 2, refused.checked)
        self.assertEqual(refused.code, 2, refused.said)
        for text in (refused.said, refused.checked):
            self.assertIn("'review-b' cannot be recomposed", text)
            self.assertIn(job_id + "/review", text)
            self.assertIn(pinned["profile_name"], text)
        self.assertEqual(Path(self.state, "deployment.json").read_bytes(), configuration)
        self.assertEqual(Path(self.state, "install-inputs.json").read_bytes(), kept)
