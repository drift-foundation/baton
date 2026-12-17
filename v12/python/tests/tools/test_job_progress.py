"""Job 05N slice 1: a Job's progress status, its truthful author, and Details.

ONE STORY on the installed fixture the stable-Work-ID suite runs: `job
progress J` sets a short status on a PARKED Job through the installed command
(argv dispatch, Job ID first), replays exactly under its --request-id, keeps
every status in `job status J`, refuses an over-length status naming how many
characters to cut and the complete retry line, records `--as P` with the
attesting owner, refuses a worker participant naming the fix, and the real
snapshot (`read_status`) carries the latest status into the real TUI Details,
wrapped in full with author and age.

WHAT IS REAL. Real Authority, Job and Control stores of an installed instance,
the real CLI entered as argv, the real shared snapshot and the real TUI frame.
No live provider, engine, network or model.
"""

import contextlib
import io
import json
import shlex
import uuid
from pathlib import Path
from unittest import mock

from baton_v12.authority import Authority
from tools import job_tui, stack_command
from tests.tools import test_job_tui, test_stable_work_id


class ProgressCase(test_stable_work_id.StableWorkIdCase):
    maxDiff = None
    def cli(self, *argv):
        """`baton-v12-stack job ...` as typed: (exit code, stdout, stderr)."""
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = stack_command.main(["job", *argv])
        return code, output.getvalue(), errors.getvalue()

    def progress(self, text, *extra, request=None, expected=0):
        code, said, err = self.cli("progress", self.compact, "--instance", self.selector, "--text", text,
                                   "--request-id", request or str(uuid.uuid4()), *extra)
        self.assertEqual(code, expected, said + err)
        return json.loads(said) if expected == 0 else err

    def history(self):
        code, said, err = self.cli("status", self.compact, "--instance", self.selector)
        self.assertEqual(code, 0, err)
        return json.loads(said)["progress"]


class TheVerbRecordsReplaysAndKeepsEveryStatus(ProgressCase):
    def test_parked_job_status_replay_history_and_no_scheduling_effect(self):
        request = str(uuid.uuid4())
        first = self.progress("Reading the TUI code", request=request)
        self.assertEqual((first["display_id"], first["author"], first["attested_by"], first["body"]),
                         (self.compact, "baton.slaw", None, "Reading the TUI code"))
        # The exact retry converges on the original receipt and adds no row.
        self.assertEqual(self.progress("Reading the TUI code", request=request), first)
        # The same request id with other text is a conflict, not a second status.
        self.assertIn("refused", self.progress("Something else", request=request, expected=2))
        self.progress("x" * 255)
        statuses = self.history()
        self.assertEqual([one["body"] for one in statuses], ["Reading the TUI code", "x" * 255])
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.project_work(self.captures[1]["work_id"])["phase"], "parked")
            self.assertIsNone(authority.work_selection(self.captures[1]["work_id"]))

    def test_over_length_is_refused_naming_the_cut_and_the_complete_retry_line(self):
        text = "y" * 250 + " tail words"
        err = self.progress(text, request="req-long", expected=2)
        self.assertIn("at most 255 characters and this one has 261", err)
        self.assertIn("Cut 6 characters", err)
        line = ("baton-v12-stack job progress " + self.compact + " --instance " + self.selector
                + " --text '" + text[:255] + "' --request-id req-long`")
        self.assertIn(line, err)
        self.assertEqual(self.history(), [])
        # The printed line, pasted, records the cut status.
        pasted = self.progress(text[:255], request="req-long")
        self.assertEqual(pasted["body"], text[:255])


class TheAuthorIsRecordedTruthfully(ProgressCase):
    def test_as_names_the_author_and_the_owner_attests(self):
        said = self.progress("Copilot: drafting the plan", "--as", "baton.prompt")
        self.assertEqual((said["author"], said["attested_by"]), ("baton.prompt", "baton.slaw"))
        own = self.progress("Owner: reviewing")
        self.assertEqual((own["author"], own["attested_by"]), ("baton.slaw", None))
        self.assertEqual([(one["author"], one["attested_by"]) for one in self.history()],
                         [("baton.prompt", "baton.slaw"), ("baton.slaw", None)])
        self.assertIn("team.member", self.progress("bad", "--as", "not a participant", expected=2))

    def deployment(self):
        from tools import instance
        return instance.layout(self.state)["deployment"]

    def test_a_worker_participant_is_refused_naming_the_owner_line(self):
        with open(self.deployment()) as handle:
            workers = [one["deployment"]["participant"] for one in json.load(handle)["workers"]]
        self.assertTrue(workers, "the installed fixture configures a worker")
        err = self.progress("I am a worker", "--as", workers[0], request="req-worker", expected=2)
        self.assertIn("the progress author is a configured worker of this instance", err)
        self.assertIn("baton-v12-stack job progress " + self.compact + " --instance " + self.selector
                      + " --text 'I am a worker' --request-id req-worker`", err)
        self.assertEqual(self.history(), [])
        # The mutation boundary refuses it too, by the membership the
        # Authority binds ITSELF: the setter takes no worker set at all, so
        # no caller can hand it an empty one (review r3).
        from baton_v12.authority import Refusal
        with Authority.open(self.owned["authority_store"]) as authority:
            with self.assertRaisesRegex(Refusal, "configured worker"):
                authority.set_work_progress(self.owner, work=self.compact, text="direct", author=workers[0],
                                            operation_id=str(uuid.uuid4()))
            with self.assertRaises(TypeError):
                authority.set_work_progress(self.owner, work=self.compact, text="direct", author=workers[0],
                                            workers=frozenset(), operation_id=str(uuid.uuid4()))
            with self.assertRaises(TypeError):
                authority.progress_faults(self.owner, work=self.compact, text="direct", author=workers[0],
                                          workers=frozenset(), operation_id=str(uuid.uuid4()))
        self.assertEqual(self.history(), [])

    def admit(self, participant):
        """SIMULATED `pool compose-worker --admit`: its written effect, one
        more review worker appended to deployment.json under a participant
        that handles no route (that verb publishes the configuration and
        registers no handler), replaced atomically as the verb replaces it."""
        import os
        with open(self.deployment()) as handle:
            document = json.load(handle)
        added = json.loads(json.dumps(next(one for one in document["workers"] if one["role"] == "review")))
        added["worker_id"] = "review-pool"
        added["deployment"]["participant"] = participant
        document["workers"].append(added)
        with open(self.deployment() + ".tmp", "w") as handle:
            json.dump(document, handle)
        os.replace(self.deployment() + ".tmp", self.deployment())
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertIsNone(authority._core._store.get(
                "SELECT 1 AS held FROM route_handler WHERE participant=?", participant))

    def test_a_pool_reviewer_without_a_route_handler_is_refused(self):
        self.admit("baton.poolrev")
        err = self.progress("Reviewing", "--as", "baton.poolrev", request="req-pool", expected=2)
        self.assertIn("configured worker", err)
        self.assertNotIn("--as", err.split("`")[1])
        # And at the setter, with nothing a caller could pass to say otherwise.
        from baton_v12.authority import Refusal
        with Authority.open(self.owned["authority_store"]) as authority:
            with self.assertRaisesRegex(Refusal, "configured worker"):
                authority.set_work_progress(self.owner, work=self.compact, text="direct", author="baton.poolrev",
                                            operation_id=str(uuid.uuid4()))
        self.assertEqual(self.history(), [])

    def test_the_membership_is_the_instances_own_deployment_and_its_publication_lock(self):
        # The Authority finds the deployment by its own store; these are the
        # names the instance layout and the publishers own.
        from baton_v12.authority import progress as held
        from tools import instance
        from tools.fresh_attempt_ports import DeploymentBinding
        import inspect
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(held.deployment_place(authority._core), self.deployment())
        self.assertIn('"' + held.PUBLICATION_LOCK + '"', inspect.getsource(DeploymentBinding._publishing))
        self.assertEqual(instance.layout(self.state)["authority_store"], self.owned["authority_store"])

    def test_a_deployment_that_is_not_this_authoritys_own_refuses_every_delegated_author(self):
        import os
        with open(self.deployment()) as handle:
            document = json.load(handle)
        self.addCleanup(Path(self.deployment()).write_text, json.dumps(document))
        for what, change in (("another Authority's uuid", dict(authority_uuid="0" * 32)),
                             ("another store", dict(authority_store=self.owned["job_store"])),
                             ("no worker list", dict(workers="none")),
                             ("a worker without a participant", dict(workers=[{"deployment": {}}]))):
            with self.subTest(what):
                with open(self.deployment(), "w") as handle:
                    json.dump(dict(document, **change), handle)
                err = self.progress("Copilot note", "--as", "baton.prompt", expected=2)
                self.assertIn("membership could not be read", err)
        # A link at the name is not the instance's own file either.
        os.replace(self.deployment(), self.deployment() + ".real")
        os.symlink(self.deployment() + ".real", self.deployment())
        self.addCleanup(os.replace, self.deployment() + ".real", self.deployment())
        self.assertIn("membership could not be read", self.progress("Copilot note", "--as", "baton.prompt", expected=2))
        self.assertEqual(self.history(), [])

    def test_a_missing_deployment_stops_only_a_delegated_author(self):
        import os
        request = str(uuid.uuid4())
        first = self.progress("Copilot: before", "--as", "baton.prompt", request=request)
        os.replace(self.deployment(), self.deployment() + ".aside")
        self.addCleanup(os.replace, self.deployment() + ".aside", self.deployment())
        # The owner's own status records: owner authentication reads no
        # worker configuration (review r3).
        own = self.progress("Owner: still here", request="req-own")
        self.assertEqual((own["author"], own["attested_by"]), ("baton.slaw", None))
        # Exact replays return their receipts, the delegated one included.
        self.assertEqual(self.progress("Owner: still here", request="req-own"), own)
        self.assertEqual(self.progress("Copilot: before", "--as", "baton.prompt", request=request), first)
        # Only a NEW delegated author fails closed. Its refusal says no retry
        # can keep the author and names the owner line; that line, pasted
        # while the deployment is still missing, records.
        err = self.progress("Copilot note", "--as", "baton.prompt", request="req-closed", expected=2)
        self.assertIn("membership could not be read (there is no deployment configuration at " + self.deployment() + ")", err)
        self.assertIn("no retry can keep --as 'baton.prompt' now", err)
        self.assertIn("--text 'Copilot note' --request-id req-closed`", err)
        self.assertEqual(len(self.history()), 2)
        words = shlex.split(err.split("`")[1])
        self.assertEqual(words[:2], ["baton-v12-stack", "job"])
        code, said, problem = self.cli(*words[2:])
        self.assertEqual(code, 0, problem)
        self.assertEqual((json.loads(said)["body"], json.loads(said)["author"]), ("Copilot note", "baton.slaw"))
        # The setter itself refuses, whatever its caller passes.
        from baton_v12.authority import Refusal
        with Authority.open(self.owned["authority_store"]) as authority:
            with self.assertRaisesRegex(Refusal, "membership could not be read"):
                authority.set_work_progress(self.owner, work=self.compact, text="direct", author="baton.prompt",
                                            operation_id=str(uuid.uuid4()))
        self.assertEqual(len(self.history()), 3)

    def test_an_exact_retry_replays_its_receipt_after_the_author_became_a_worker(self):
        request = str(uuid.uuid4())
        first = self.progress("Copilot: drafting", "--as", "baton.prompt", request=request)
        with Authority.open(self.owned["authority_store"]) as authority:
            authority._core._store.run("INSERT INTO route_handler SELECT route, 'baton.prompt' FROM route_handler LIMIT 1")
        self.assertEqual(self.progress("Copilot: drafting", "--as", "baton.prompt", request=request), first)
        with Authority.open(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.set_work_progress(self.owner, work=self.compact, text="Copilot: drafting",
                                                         author="baton.prompt", operation_id=request),
                             {("operation_id" if key == "request_id" else key): value for key, value in first.items()})
        # A NEW act by that author is now refused, inside the transaction.
        self.assertIn("handles a route", self.progress("Again", "--as", "baton.prompt", expected=2))
        self.assertEqual(len(self.history()), 1)

    def publishing(self):
        from tools.fresh_attempt_ports import DeploymentBinding
        return DeploymentBinding(Path(self.state))._publishing()

    def test_a_delegated_act_waits_for_a_publisher_and_sees_what_it_published(self):
        # A publisher holds the instance's publication lock. A delegated
        # status started meanwhile does not record against the membership it
        # found; it waits, and is judged by what the publisher published.
        import threading
        done = []
        with self.publishing():
            posting = threading.Thread(target=lambda: done.append(self.cli(
                "progress", self.compact, "--instance", self.selector, "--text", "Reviewing", "--as", "baton.poolrev",
                "--request-id", "req-race")))
            posting.start()
            posting.join(0.6)
            self.assertTrue(posting.is_alive(), "the act did not wait for the publisher")
            self.assertEqual(self.history(), [])
            self.admit("baton.poolrev")
        posting.join(30)
        self.assertFalse(posting.is_alive())
        code, said, err = done[0]
        self.assertEqual(code, 2, said + err)
        self.assertIn("configured worker", err)
        self.assertEqual(self.history(), [])

    def test_the_publication_lock_is_held_until_the_status_is_committed(self):
        import fcntl
        import os
        import sqlite3
        from baton_v12.authority import progress as held
        from baton_v12.authority.store import Store
        seen = []
        replay = Store.replay

        def probed(store, *args, **kwargs):
            value = replay(store, *args, **kwargs)
            # Back from the transaction, still inside the setter: another
            # connection already reads the committed row, and a publisher
            # still cannot take its exclusive lock.
            reading = sqlite3.connect("file:" + self.owned["authority_store"] + "?mode=ro", uri=True)
            try:
                committed = reading.execute("SELECT COUNT(*) FROM work_progress").fetchone()[0]
            finally:
                reading.close()
            descriptor = os.open(os.path.join(self.state, held.PUBLICATION_LOCK), os.O_RDWR)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append((committed, "free"))
            except BlockingIOError:
                seen.append((committed, "held"))
            finally:
                os.close(descriptor)
            return value

        with mock.patch.object(Store, "replay", probed):
            self.progress("Copilot: drafting", "--as", "baton.prompt")
            self.assertEqual(seen, [(1, "held")])
            # The owner's own status reads no membership and holds nothing.
            self.progress("Owner: reviewing")
            self.assertEqual(seen[1:], [(2, "free")])
        with self.publishing():
            pass

    def test_a_publisher_that_keeps_the_lock_refuses_the_act_naming_the_same_line(self):
        from baton_v12.authority import progress as held
        with mock.patch.object(held, "PUBLICATION_WAIT", 0.2), self.publishing():
            err = self.progress("Copilot: waiting", "--as", "baton.prompt", request="req-busy", expected=2)
            self.assertIn("is being published by another command", err)
            self.assertIn("--text 'Copilot: waiting' --request-id req-busy --as baton.prompt`", err)
            # The owner's own status does not wait for the publisher.
            self.progress("Owner: meanwhile")
        self.assertEqual([one["body"] for one in self.history()], ["Owner: meanwhile"])
        words = shlex.split(err.split("`")[1])
        code, said, problem = self.cli(*words[2:])
        self.assertEqual(code, 0, problem)
        self.assertEqual((json.loads(said)["body"], json.loads(said)["author"]), ("Copilot: waiting", "baton.prompt"))

    def test_option_like_text_with_a_malformed_author_pastes_through_the_installed_parser(self):
        # Review r3: `--text=--help` with a bad --as printed a retry spelled
        # `--text --help`, which the installed command reads as a request for
        # help. The retry joins such text to its option as one quoted word;
        # it is pasted here through the real installed argv entry.
        for text in ("--help", "-h", "--as baton.impl-a", "-- a 'quoted' status"):
            with self.subTest(text):
                code, said, err = self.cli("progress", self.compact, "--instance", self.selector, "--text=" + text,
                                           "--request-id", str(uuid.uuid4()), "--as", "not a participant")
                self.assertEqual(code, 2, said + err)
                self.assertIn("team.member", err)
                line = err.split("`")[1]
                self.assertIn(" " + shlex.quote("--text=" + text) + " ", line)
                words = shlex.split(line)
                self.assertIn("--text=" + text, words)
                self.assertNotIn("--as", words)
                code, said, problem = self.cli(*words[2:])
                self.assertEqual(code, 0, said + problem)
                self.assertEqual((json.loads(said)["body"], json.loads(said)["author"]), (text, "baton.slaw"))
        # Spelled apart, the installed command does not take it as text.
        code, said, err = self.cli("progress", self.compact, "--instance", self.selector, "--text", "--help",
                                   "--request-id", str(uuid.uuid4()))
        self.assertNotIn('"body"', said)
        self.assertEqual(len(self.history()), 4)

    def test_blank_text_malformed_author_and_a_conflicting_request_name_complete_fixes(self):
        blank = self.progress("   ", request="req-blank", expected=2)
        self.assertIn("must be nonblank", blank)
        self.assertIn("--text 'Working on B' --request-id req-blank`", blank)
        malformed = self.progress("Fine text", "--as", "not a participant", request="req-bad", expected=2)
        self.assertIn("team.member", malformed)
        self.assertIn("--text 'Fine text' --request-id req-bad`", malformed)
        self.assertNotIn("--as", malformed.split("`")[1])
        self.progress("First", request="req-used")
        conflict = self.progress("Second", request="req-used", expected=2)
        self.assertIn("already recorded a different act", conflict)
        fresh = conflict.split("`")[1].split("--request-id ")[1]
        self.assertNotEqual(fresh, "req-used")
        uuid.UUID(fresh)
        self.assertEqual([one["body"] for one in self.history()], ["First"])


class ADiagnosticPastesWithASpacedInstancePath(ProgressCase):
    def setUp(self):
        # The whole case root under a directory whose name holds a space, chosen
        # where the installed fixture chooses its disk root, so every path the
        # instance derives -- its selector included -- carries the space.
        import shutil
        import tempfile
        from unittest import mock
        from tests.tools import test_bootstrap
        spaced = tempfile.mkdtemp(prefix="v12 05N spaced ", dir=test_bootstrap._disk_root_outside_the_checkout())
        self.addCleanup(shutil.rmtree, spaced, True)
        chosen = mock.patch.object(test_bootstrap, "_disk_root_outside_the_checkout", lambda: spaced)
        chosen.start()
        self.addCleanup(chosen.stop)
        super().setUp()

    def paste(self, err):
        """The fix line inside the diagnostic, run exactly as a shell would split it."""
        line = err.split("`")[1]
        words = shlex.split(line)
        self.assertEqual(words[:2], ["baton-v12-stack", "job"])
        return self.cli(*words[2:])

    def pasted(self, err):
        code, said, problem = self.paste(err)
        self.assertEqual(code, 0, problem)
        return json.loads(said)

    def test_every_fix_line_pastes(self):
        self.assertIn(" ", self.selector)
        err = self.progress("z" * 300, "--as", "baton.prompt", request="req-paste", expected=2)
        self.assertIn(shlex.quote(self.selector), err)
        said = self.pasted(err)
        self.assertEqual((said["body"], said["author"]), ("z" * 255, "baton.prompt"))
        # Each refusal class, alone.
        self.assertEqual(self.pasted(self.progress(" \t ", request="req-blank", expected=2))["body"], "Working on B")
        self.assertEqual(self.pasted(self.progress("Another", request="req-paste", expected=2))["body"], "Another")
        self.assertEqual(self.pasted(self.progress("Bad id", request="not an id!", expected=2))["body"], "Bad id")
        said = self.pasted(self.progress("Bad author", "--as", "no-dot", expected=2))
        self.assertEqual((said["body"], said["author"]), ("Bad author", "baton.slaw"))
        # 255 spaces then "x": cutting leaves a blank text, so the retry says
        # what is happening now instead.
        err = self.progress(" " * 255 + "x", request="req-spaces", expected=2)
        self.assertIn("Cut 1 character", err)
        self.assertEqual(self.pasted(err)["body"], "Working on B")
        # Combined faults, fixed at once: a worker author AND a reused id.
        self.progress("Taken", request="req-both")
        err = self.progress("Both wrong", "--as", "baton.impl-a", request="req-both", expected=2)
        self.assertIn("configured worker", err)
        self.assertIn("already recorded a different act", err)
        said = self.pasted(err)
        self.assertEqual((said["body"], said["author"]), ("Both wrong", "baton.slaw"))
        # A valid delegated author is KEPT when only the id is fixed.
        self.progress("Mine", "--as", "baton.prompt", request="req-keep")
        err = self.progress("Mine again", "--as", "baton.prompt", request="req-keep", expected=2)
        self.assertIn("--as baton.prompt`", err)
        said = self.pasted(err)
        self.assertEqual((said["body"], said["author"], said["attested_by"]), ("Mine again", "baton.prompt", "baton.slaw"))
        # Over-length, blank-after-cut, bad author and bad id together.
        err = self.progress(" " * 300, "--as", "x", request="bad id", expected=2)
        for fault in ("request id", "team.member", "Cut 45 characters"):
            self.assertIn(fault, err)
        self.assertEqual(self.pasted(err)["body"], "Working on B")
        self.assertEqual(len(self.history()), 11)


class DetailsShowTheLatestStatus(ProgressCase):
    def test_snapshot_carries_the_latest_and_details_wrap_it_in_full(self):
        self.progress("First status")
        long = ("Implementing slice one of the progress status: the verb, the truthful author and the "
                "Details line; next the host rows.")
        self.progress(long, "--as", "baton.prompt")
        doc = self.snapshot_document()
        row = next(work for work in doc["works"] if work["work_id"] == self.captures[1]["work_id"])
        self.assertEqual((row["progress"]["body"], row["progress"]["author"], row["progress"]["attested_by"]),
                         (long, "baton.prompt", "baton.slaw"))
        session = job_tui.Session(test_job_tui.Fed(doc))
        test_job_tui.read(session)
        target = (self.owned["authority_uuid"], self.captures[1]["work_id"])
        while session.state.job_id != target:
            session.key("down")
        session.key("open")
        for columns in (60, 200):
            lines = session.frame(40, columns).lines
            self.assertLessEqual(max(map(len, lines)), columns)
            text = " ".join(line.strip() for line in lines)
            self.assertIn("Progress (baton.prompt, attested by baton.slaw, ", text)
            self.assertIn("): " + long, " ".join(text.split()))
            self.assertNotIn("First status", text)
