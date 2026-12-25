"""Job 092 M3: cross-team mail delivered to a Job's workers (plan 3.1-3.4; MAIL.md "Delivery to workers").

REAL here: the Job, Authority and Control stores, the inbox journal and the read-only worker exchange, the composed
serving deployment with the actual `claude_agent` workload (`tests.tools.test_native_handoffs.HandoffJobCase`), the
status projection and the shared status reader. SIMULATED: the provider is the fixtures' deterministic process seam
(no live model, no daemon, no container); a mail post is recorded on the Job exactly as `mail receive` records one
(`mail.post_text` in its `mail-<thread>` thread), without a second instance.
"""
import io
import json
import os
import uuid
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest import TestCase, mock

from baton_v12 import mail
from baton_v12.authority.catalog import _Owner
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import mail_delivery, main_thread, native_handoffs, worker_inbox
from baton_v12.provider_policy import conversation
from baton_v12.worker_manager import exchange
from tests.job_manager import test_native_handoffs as fixture
from tests.job_manager.fixtures import WORK_A
from tests.tools import test_native_handoffs as composed_fixture
from tests.tools import test_stage_execution as traversal

THREAD = "0f6a2f52-3c1e-4d3a-9d6b-5f0f8f1a2b3c"
OTHER = "team-b"


def _id(seed):
    """A stable lowercase UUIDv4 for SEED."""
    return str(uuid.UUID(bytes=uuid.uuid5(uuid.NAMESPACE_URL, seed).bytes, version=4))


def message(seed, body, *, thread=THREAD, direction="in", closes=False, replies=()):
    """One envelope of THREAD between team-a (this team) and team-b."""
    sender, receiver = (OTHER, "team-a") if direction == "in" else ("team-a", OTHER)
    return mail.envelope(message_id=_id(seed), thread_id=thread, in_reply_to=list(replies), sender=sender,
                         sender_job=None, receiver=receiver, subject="About " + seed, regarding=[], closes=closes,
                         created_at="2026-12-23T00:00:00.000Z", body=body, team_name=lambda value: True)


class Posting:
    """Records mail and owner posts on a Work through the Authority, as `mail receive` and `job thread post` do."""

    def with_mailbox(self):
        """09T: this instance's mail is set up (a real private mailbox; its configuration read is the patched seam),
        so a review acceptance takes the intake lock and its Run owes the mail it received."""
        import shutil, tempfile
        root = tempfile.mkdtemp(prefix="mail-cutoff-")
        self.addCleanup(shutil.rmtree, root, True)
        self.box = mail.make_mailbox(os.path.join(root, "mailbox"))
        patched = mock.patch.object(mail_delivery, "mailbox", return_value=self.box)
        patched.start()
        self.addCleanup(patched.stop)
        return self.box

    def owner_of(self, authority):
        return _Owner(authority_uuid=authority.authority_uuid, participant=fixture.OWNER,
                      principal=authority.principal_of(fixture.OWNER), uid=os.getuid(), sources=())

    def record_mail(self, authority, work, document, direction="in", owner=None):
        owner = owner or self.owner_of(authority)
        name = mail.thread_name(document["thread_id"])
        if name not in {one["thread"] for one in authority.work_discussion(work)["threads"]}:
            authority.open_work_thread(owner, work=work, thread=name, operation_id="open-" + name + "-" + work)
        return authority.post_work_discussion(owner, work=work, thread=name, body=mail.post_text(document, direction),
                                              operation_id="post-" + document["message_id"] + "-" + work)

    def owner_post(self, authority, work, text, operation, thread="owner"):
        owner = self.owner_of(authority)
        if thread not in {one["thread"] for one in authority.work_discussion(work)["threads"]}:
            authority.open_work_thread(owner, work=work, thread=thread, operation_id="open-" + thread + "-" + work)
        return authority.post_work_discussion(owner, work=work, thread=thread, body=text, operation_id=operation)


class MailInTheInbox(Posting, fixture.HandoffCase):
    """Plan 3.2 and 3.1 over the real inbox journal, Authority and exchange."""

    def test_mail_is_another_teams_message_and_owner_guidance_stays_a_ruling(self):
        import worker_inbox as confined
        question = message("q1", "Does your API take a cursor?")
        self.record_mail(self.authority, WORK_A, question)
        self.owner_post(self.authority, WORK_A, "Owner ruling: keep the API stable", "ruling")
        # A post in a mail- thread whose line 1 is no record (not writable through `job thread post`, which refuses
        # the reserved names) is ordinary discussion, never mail.
        self.owner_post(self.authority, WORK_A, "note without a record", "plain", thread=mail.thread_name(THREAD))
        entries = worker_inbox.read(self.jobs, self.authority, "job-a")["entries"]
        kinds = [(one["kind"], one["origin"]["kind"]) for one in entries if "origin" in one]
        self.assertEqual(kinds, [(worker_inbox.MAIL, "mail"), (main_thread.RULING, "work-thread"),
                                 (main_thread.RULING, "work-thread")])
        first = entries[0]
        self.assertEqual(first["origin"], {"kind": "mail", "work_id": WORK_A, "thread": mail.thread_name(THREAD),
                                           "team": OTHER, "message_id": question["message_id"]})
        self.assertEqual(first["body"], mail.post_text(question, "in"))
        delivery = exchange.materialize(os.path.join(self.root, "mail-exchange"), attempt_id="mail-attempt",
                                        workspace_group=self.group)
        worker_inbox.exchange_tick(self.jobs, self.authority, "job-a", delivery)
        fetched = confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)["entries"]
        self.assertEqual([one["kind"] for one in fetched], [worker_inbox.MAIL, main_thread.RULING, main_thread.RULING])
        rulings = confined.rulings(command_root=delivery.command_root)["entries"]
        self.assertEqual([one["body"]["text"] for one in rulings], ["Owner ruling: keep the API stable",
                                                                    "note without a record"])
        self.assertIn("mail.message", confined.INSTRUCTIONS)

    def test_the_mail_published_to_an_attempt_and_handled_by_it_is_read_by_name(self):
        """09W: the per-message delivery the TUI's Messages tab shows -- published into an attempt's exchange during
        its turn (`published_to`, the inbox delivery records) and handled by its catch-up (`handled_by`) -- is read
        from the same evidence `unhandled` settles by, each message by its own inbox entry."""
        question = message("p1", "Which page size?")
        self.record_mail(self.authority, WORK_A, question)
        self.owner_post(self.authority, WORK_A, "Owner ruling: 50", "ruling-p1")
        page = worker_inbox.read(self.jobs, self.authority, "job-a")
        publications = mail_delivery.mail_publications(self.jobs, "job-a")
        self.assertEqual([row["message_id"] for _, row, _ in publications], [question["message_id"]], "mail only, once")
        self.assertEqual(mail_delivery.published_to(self.jobs, "job-a", "turn-1", publications), [])
        worker_inbox.published(self.jobs, "job-a", "turn-1", page)
        self.assertEqual(mail_delivery.published_to(self.jobs, "job-a", "turn-1", publications), [question["message_id"]])
        self.assertEqual(mail_delivery.published_to(self.jobs, "job-a", "turn-2", publications), [])
        # Review r2: the phase-start page is frozen before the launch, not published during the turn -- a refused
        # launch never read it (what a launch carried is `launch_delivered`).
        worker_inbox.phase_start(self.jobs, self.authority, "job-a", "turn-3")
        self.assertEqual(mail_delivery.published_to(self.jobs, "job-a", "turn-3", publications), [])
        self.assertEqual(mail_delivery.handled_by(self.control, "turn-1", publications), [], "no catch-up retained")
        with mock.patch.object(mail_delivery, "_handled", return_value={publications[0][0]}):
            self.assertEqual(mail_delivery.handled_by(self.control, "turn-1", publications), [question["message_id"]])
        with mock.patch.object(mail_delivery, "_handled", return_value={publications[0][0] + 1}):
            self.assertEqual(mail_delivery.handled_by(self.control, "turn-1", publications), [], "another entry names nothing")
        self.assertEqual(mail_delivery.handled_by(self.control, "turn-1", []), [])

    def test_the_conversation_is_independent_of_an_owner_start_page_and_a_crowded_inbox(self):
        from baton_v12.job_manager import owner_phase_start
        # A CROWDED INBOX: 130 earlier owner posts already published, so the first page of 128 holds none of the mail.
        for number in range(130):
            self.owner_post(self.authority, WORK_A, "crowding note " + str(number), "crowd-" + str(number))
        worker_inbox.read(self.jobs, self.authority, "job-a")
        early = message("early", "Please also export the totals.")
        self.record_mail(self.authority, WORK_A, early)
        worker_inbox.read(self.jobs, self.authority, "job-a")
        # AN OWNER START published after the mail: its attempt's page begins at the Start instruction.
        note = main_thread.note(self.jobs, self.authority, "job-a", "Start the implementation now",
                                actor=dict(authority_uuid=self.AUTHORITY, participant=fixture.OWNER,
                                           principal=self.authority.principal_of(fixture.OWNER), uid=os.getuid()),
                                operation_id="start-note")
        with mock.patch.object(owner_phase_start, "for_attempt", return_value={"message_id": note["message_id"]}):
            started = worker_inbox.phase_start(self.jobs, self.authority, "job-a", "started-attempt")
        self.assertEqual(started["entries"][0]["message_id"], note["message_id"])
        crowded = worker_inbox.phase_start(self.jobs, self.authority, "job-a", "crowded-attempt")
        self.assertEqual(len(crowded["entries"]), worker_inbox.MAX_ENTRIES)
        for page in (started, crowded):
            self.assertNotIn(early["message_id"], json.dumps(page))
        member = mail_delivery.conversation(self.jobs, self.authority, "job-a")
        self.assertEqual(conversation.message_ids(member), [early["message_id"]])
        [thread] = member["threads"]
        self.assertEqual((thread["team"], thread["records"][0]["body"]), (OTHER, "Please also export the totals."))
        self.assertIn("Please also export the totals.", conversation.render(member))
        self.assertIn("NOT owner guidance", conversation.render(member))

    def test_a_thread_this_team_closed_is_delivered_from_its_summary_and_a_peer_closing_shortens_nothing(self):
        first = message("c1", "x" * 14000)
        peer = message("c0", "We close this from our side.", closes=True, replies=[first["message_id"]])
        self.record_mail(self.authority, WORK_A, first)
        self.record_mail(self.authority, WORK_A, peer)
        self.assertEqual(conversation.message_ids(mail_delivery.conversation(self.jobs, self.authority, "job-a")),
                         [first["message_id"], peer["message_id"]])
        summary = message("c2", "Summary: totals agreed.", direction="out", closes=True, replies=[first["message_id"]])
        self.record_mail(self.authority, WORK_A, summary, "out")
        member = mail_delivery.conversation(self.jobs, self.authority, "job-a")
        self.assertEqual(conversation.message_ids(member), [summary["message_id"]])
        later = message("c3", "One more question.", replies=[summary["message_id"]])
        self.record_mail(self.authority, WORK_A, later)
        self.assertEqual(conversation.message_ids(mail_delivery.conversation(self.jobs, self.authority, "job-a")),
                         [summary["message_id"], later["message_id"]])

    def delivered(self, attempt, member):
        native_handoffs.record_delivery(self.control, attempt_id=attempt, document={
            "schema": native_handoffs.CONTEXT_SCHEMA, "role": "implementation", "job_id": "job-a",
            "conversation": member})

    def waiting(self):
        return [one["message_id"] for one in mail_delivery.unhandled(self.jobs, self.control, "job-a")]

    def test_rule_b_a_message_is_settled_only_by_name(self):
        """RULE B, ONE TABLE: a message is settled only by its own name -- delivered at a launch of the Run
        (`conversation.message_ids`), named by a catch-up attachment through the inbox entry carrying it, or `mail
        settle` naming it. Every other message -- closing (either direction), later, a reply (either direction), a
        summary -- settles nothing."""
        question = message("u1", "Which encoding?")
        self.record_mail(self.authority, WORK_A, question)
        self.assertEqual(self.waiting(), [], "nothing published to this Run yet")
        worker_inbox.read(self.jobs, self.authority, "job-a")
        [waiting] = mail_delivery.unhandled(self.jobs, self.control, "job-a")
        self.assertEqual((waiting["message_id"], waiting["team"]), (question["message_id"], OTHER))
        exits = mail_delivery.unhandled_exits(WORK_A, [question["message_id"]], "<instance>")
        self.assertEqual([(one["label"], one["command"][1:4]) for one in exits],
                         [("settle", ["mail", "settle", question["message_id"]])])
        with self.assertRaises(ContractRefusal) as held:
            mail_delivery.require_handled(self.jobs, self.control, "job-a")
        self.assertIn("arrived during the Run and was not handled", str(held.exception))
        self.assertEqual([one["label"] for one in held.exception.exits], ["settle"])
        never = (("reply-out", dict(direction="out", replies=[question["message_id"]]), "out"),
                 ("reply-in", dict(replies=[question["message_id"]]), "in"),
                 ("later-in", {}, "in"),
                 ("closing-in", dict(closes=True, replies=[question["message_id"]]), "in"),
                 ("closing-out", dict(direction="out", closes=True, replies=[question["message_id"]]), "out"),
                 ("summary-out", dict(direction="out", closes=True), "out"))
        incoming = [question["message_id"]]
        for seed, shape, direction in never:
            with self.subTest(settles_nothing=seed):
                document = message(seed, "Not a name: " + seed, **shape)
                self.record_mail(self.authority, WORK_A, document, direction)
                worker_inbox.read(self.jobs, self.authority, "job-a")
                if direction == "in":
                    incoming.append(document["message_id"])
                self.assertEqual(self.waiting(), incoming)
        # THIS TEAM'S DELIVERED SUMMARY stands for nothing: the launch delivered only what message_ids names.
        member = mail_delivery.conversation(self.jobs, self.authority, "job-a")
        self.assertEqual(conversation.message_ids(member), [_id("summary-out")])
        with mock.patch.object(mail_delivery, "_attempts", return_value=["summary-attempt"]):
            self.delivered("summary-attempt", member)
            self.assertEqual(self.waiting(), incoming)
        # BY NAME: a launch that delivered the message (message_ids).
        whole = {"threads": [dict(member["threads"][0], records=[
            dict(record=mail.post_record(mail.thread_name(THREAD), mail.post_text(question, "in")),
                 header=mail.post_parts(mail.thread_name(THREAD), mail.post_text(question, "in"))[1], body="Which encoding?")])]}
        with mock.patch.object(mail_delivery, "_attempts", return_value=["named-attempt"]):
            self.delivered("named-attempt", whole)
            self.assertEqual(self.waiting(), incoming[1:])
        # BY NAME: a catch-up attachment naming the inbox entry that carries it (and no other).
        sequences = {one["origin"]["message_id"]: one["sequence"]
                     for one in worker_inbox.read(self.jobs, self.authority, "job-a")["entries"] if "origin" in one
                     and one["origin"]["kind"] == "mail"}
        with mock.patch.object(mail_delivery, "_attempts", return_value=["turn-attempt"]), \
                mock.patch.object(mail_delivery, "_handled", return_value={sequences[incoming[1]]}):
            self.assertEqual(self.waiting(), [incoming[0]] + incoming[2:])
        # BY NAME: the owner settles one message, and only that one; a replay is the same record.
        for _ in range(2):
            mail_delivery.settle(self.jobs, "job-a", incoming[2], "answered by phone")
        self.assertEqual(self.waiting(), [incoming[0], incoming[1]] + incoming[3:])

    def test_the_cutoff_is_the_authority_position_the_verdict_recorded_never_a_fresh_read(self):
        """09T: `at_verdict` publishes what the Authority holds and answers its Authority position; `unhandled` compares
        each message's Authority position with the cutoff the verdict recorded (`cutoff`), never reads again."""
        before = message("b1", "Before the verdict.")
        self.record_mail(self.authority, WORK_A, before)
        # THE CUTOFF PUBLISHES WHAT THE AUTHORITY HOLDS, even mail no inbox tick published.
        with mock.patch.object(mail_delivery, "mailbox", return_value=None):
            sampled = mail_delivery.at_verdict(self.jobs, self.authority, "job-a", "review-attempt")
        seq = max(post["seq"] for post in self.authority.work_discussion(WORK_A)["posts"])
        self.assertEqual(sampled, {"position": seq, "mailbox": False})
        self.assertEqual(self.waiting(), [before["message_id"]])
        after = message("b2", "After the verdict.")
        self.record_mail(self.authority, WORK_A, after)
        worker_inbox.read(self.jobs, self.authority, "job-a")
        with mock.patch.object(mail_delivery, "cutoff", return_value=dict(sampled, mailbox=True)):
            self.assertEqual(self.waiting(), [before["message_id"]])
        # Accepted with no mail set up: nothing could be received, so nothing holds the Run.
        with mock.patch.object(mail_delivery, "cutoff", return_value=sampled):
            self.assertEqual(self.waiting(), [])
        # No verdict recorded a cutoff: every published message counts.
        self.assertIsNone(mail_delivery.cutoff(self.jobs, self.control, "job-a"))
        self.assertEqual(self.waiting(), [before["message_id"], after["message_id"]])

    def test_a_malformed_catchup_attachment_handles_nothing(self):
        from baton_v12 import worker_response
        from baton_v12.worker_manager import manifests, output, review_response
        valid = {"entries": [{"sequence": 3, "disposition": "applied", "reason": "done"}]}
        for report, handled in ((valid, {3}), ({"entries": 1}, set()), ([1], set()), ({"entries": [{"sequence": 3}]}, set()),
                                ({"entries": [{"sequence": 3, "disposition": "applied", "reason": " "}]}, set()),
                                ({"entries": [{"sequence": True, "disposition": "applied", "reason": "r"}]}, set()),
                                ({"entries": [valid["entries"][0], {"sequence": 4, "disposition": "maybe",
                                                                    "reason": "r"}]}, set())):
            with self.subTest(report=report), \
                    mock.patch.object(output, "frozen_output_of", return_value={"manifest_digest": "d"}), \
                    mock.patch.object(manifests, "load_manifest", return_value={"outputs": [
                        {"result_metadata": {worker_response.SCHEMA: {}}}]}), \
                    mock.patch.object(review_response, "_claimed_files", return_value=(
                        {mail_delivery.CATCHUP}, lambda name, limit: json.dumps(report).encode())):
                self.assertEqual(mail_delivery._handled(self.control, "attempt"), handled)


class WorkerRendering(TestCase):
    """The worker's side of plan 3.1-3.2: the one renderer, the legacy context's bound digest, 05K normal resume and
    the same-session inbox catch-up, over the real adapter with its provider process simulated."""

    MEMBER = {"threads": [{"thread_id": THREAD, "team": OTHER, "records": [{
        "record": {"schema": mail.POST_SCHEMA, "message_id": _id("w1"), "thread_id": THREAD, "dir": "in",
                   "team": OTHER, "in_reply_to": [], "closes": False, "created_at": "2026-12-23T00:00:00.000Z"},
        "header": "Subject: About w1\nFrom team-b to team-a", "body": "Please keep the field names."}]}]}

    def context(self, member=MEMBER):
        return {"schema": native_handoffs.CONTEXT_SCHEMA, "role": "implementation", "job_id": "job-a",
                "conversation": member}

    def test_host_and_worker_compose_the_same_bound_prompt(self):
        import tempfile
        import baton_worker
        import claude_agent
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import ControlStore, provider_context
        task = {"instructions": "Implement the change.", "verification": ["python3", "-m", "unittest"]}
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root, 0o700)
            control = ControlStore.open(os.path.join(root, "control.sqlite3"), incarnation="mail-digest",
                                        clock=lambda: "2026-12-23T00:00:00.000Z")
            self.addCleanup(control.close)
            native_handoffs.record_delivery(control, attempt_id="ctx-attempt", document=self.context())
            host = provider_context._placed_prompt(control, "ctx-attempt", task, None, None)
            native_handoffs.record_delivery(control, attempt_id="plain-attempt", document={
                "schema": native_handoffs.CONTEXT_SCHEMA, "role": "implementation", "job_id": "job-a"})
            self.assertEqual(provider_context._placed_prompt(control, "plain-attempt", task, None, None),
                             provider_context.context_prompt(task))
        self.assertEqual(host, claude_agent._prompt(task) + conversation.render(self.MEMBER))
        self.assertIn("Please keep the field names.", host)
        contextual = dict(model="fixture-model", mode="open", conversation_id="fixture-session")
        argv = [claude_agent.PROVIDER_PROGRAM, *claude_agent.PROVIDER_ARGUMENTS, "--model", contextual["model"],
                "--session-id", contextual["conversation_id"], host]
        contextual.update(prompt_digest=digest_of_bytes(host.encode()), argv_digest=baton_worker.digest(argv))
        self.assertEqual(contextual["prompt_digest"], claude_agent._task_digest(host.encode()))
        agent = claude_agent.ClaudeAgent()
        agent._seen = {"role": "implementation"}

        class Reached(Exception):
            pass
        for delivered, reached in ((self.context(), True), ({k: v for k, v in self.context().items()
                                                              if k != "conversation"}, False)):
            with self.subTest(delivered="conversation" in delivered), \
                    mock.patch.object(claude_agent, "_handoff_context", return_value=delivered), \
                    mock.patch.object(claude_agent, "_report_operation", return_value=False), \
                    mock.patch.object(agent, "_context_bound", return_value=contextual), \
                    mock.patch.object(agent, "_turn_correction", return_value=(None, None)), \
                    mock.patch.object(agent, "_provider_selection", return_value=None), \
                    mock.patch.object(agent, "_context_intent"), mock.patch.object(agent, "_context_result"), \
                    mock.patch.object(agent, "_bound_activity", side_effect=Reached):
                if reached:
                    with self.assertRaises(Reached):
                        agent._provider(task, claude_agent.OUTPUT_ROOT, None, None)
                else:
                    with self.assertRaisesRegex(claude_agent.TaskRefusal, "actual context prompt or argv disagrees"):
                        agent._provider(task, claude_agent.OUTPUT_ROOT, None, None)

    def test_a_fresh_and_a_normal_resume_turn_carry_the_conversation(self):
        import claude_agent
        import worker_inbox as confined
        agent = claude_agent.ClaudeAgent()
        agent._seen = {"role": "implementation"}

        class Reached(Exception):
            pass
        for plan in (None, {"probe": True, "requested": "session-05k"}):
            with self.subTest(resume=plan is not None), \
                    mock.patch.object(claude_agent, "_handoff_context", return_value=self.context()), \
                    mock.patch.object(claude_agent, "_report_operation", return_value=False), \
                    mock.patch.object(agent, "_context_bound", return_value=None), \
                    mock.patch.object(agent, "_provider_selection", return_value=None), \
                    mock.patch.object(agent, "_resume_plan", return_value=plan), \
                    mock.patch.object(confined, "available", return_value=False), \
                    mock.patch.object(agent, "_bound_activity", side_effect=Reached), \
                    mock.patch.object(agent, "provider_argv", side_effect=lambda prompt: ["claude", "--print", prompt]) as made:
                with self.assertRaises(Reached):
                    agent._provider({}, None, None, None, prompt="the turn's prompt")
                made.assert_called_once_with("the turn's prompt" + conversation.render(self.MEMBER))
        # The phase-start page does not repeat the delivered mail; every other entry stays.
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            command, events = os.path.join(root, "command"), os.path.join(root, "events")
            os.mkdir(command), os.mkdir(events)
            Path(command, ".inbox.json").write_text(json.dumps({"attempt_id": "a"}))
            page = {"entries": [dict(sequence=1, message_id="m1", author="o", kind="mail.message", body="mail text",
                                     phase=None),
                                dict(sequence=2, message_id="m2", author="o", kind="main.note", body="a note",
                                     phase=None)], "last_sequence": 2}
            Path(command, ".inbox-start.json").write_text(json.dumps(page))
            with confined.channel(command, events):
                self.assertIn("mail text", confined.prompt())
                self.assertNotIn("mail text", confined.prompt(True))
                self.assertIn("a note", confined.prompt(True))

    def test_a_malformed_member_refuses_before_the_provider(self):
        import claude_agent
        broken = json.loads(json.dumps(self.MEMBER))
        broken["threads"][0]["records"][0]["record"]["thread_id"] = "another"
        for member in (broken, {"threads": []}, {"threads": [], "more": 1}):
            with self.subTest(member=member), self.assertRaises(ValueError):
                conversation.check(member)
        self.assertEqual(conversation.render(None), "")

    def test_rule_a_the_bounds_are_measured_on_exact_bytes(self):
        """RULE A, ONE TABLE. (1) The launch hold: the exact assignment-context bytes the worker reads, a continuation
        included, at 64 KiB +-1. (2) The conversation is always placed inline, after the task's prompt and before the
        inbox addendum (after its removals). (3) Transport, mail or not: a provider argv whose prompt one argument
        carries is unchanged; one byte more and the prompt travels on stdin (Claude: no prompt operand; Codex: `-`),
        never a refusal. (4) Without mail the prompt is the prompt, however long."""
        import claude_agent
        bound = conversation.MAX_PROMPT_BYTES
        for size, over in ((bound - 1, None), (bound, None), (bound + 1, bound + 1)):
            with self.subTest(prompt_bytes=size):
                self.assertEqual(conversation.over_bound("\u00e9" * (size // 2) + "x" * (size % 2)), over)
        rendered = conversation.render(self.MEMBER)
        after = "\n\nInbox addendum, its mail entries already removed."
        self.assertEqual(conversation.placed("T" * 200000, self.MEMBER, after), "T" * 200000 + rendered + after)
        limit = conversation.MAX_ARGUMENT_BYTES
        for program, rest in (("claude", ["--print", "--model", "m"]), ("/usr/bin/codex", ["exec", "resume", "s"])):
            for size, carried in ((limit - 1, False), (limit, False), (limit + 1, True)):
                with self.subTest(program=program, prompt_bytes=size):
                    prompt = "\u00e9" * (size // 2) + "x" * (size % 2)  # two bytes a character: the bytes count
                    self.assertEqual(len(prompt.encode()), size)
                    argv, given = conversation.carried([program, *rest, prompt])
                    if not carried:
                        self.assertEqual((argv, given), ([program, *rest, prompt], None))
                    else:
                        self.assertEqual(given, prompt.encode())
                        self.assertEqual(argv, [program, *rest] + (["-"] if program.endswith("codex") else []))
        for size in (10, limit + 10):
            self.assertEqual(conversation.placed("T" * size, None, after), "T" * size + after)

    def test_rule_a_the_worker_places_the_conversation_and_a_long_prompt_travels_on_stdin(self):
        """The real adapter: a turn with no mail keeps its 12.14.5 prompt at any size (no new refusal); the
        conversation is inline, with the inbox addendum after its mail entries were removed; and the provider
        process is launched with a prompt one argument cannot carry on its stdin (E2BIG is never met)."""
        import subprocess
        import tempfile
        import claude_agent
        import worker_inbox as confined
        agent = claude_agent.ClaudeAgent()
        agent._seen = {"role": "implementation"}

        class Reached(Exception):
            pass
        with tempfile.TemporaryDirectory() as root:
            command, events = os.path.join(root, "command"), os.path.join(root, "events")
            os.mkdir(command), os.mkdir(events)
            Path(command, ".inbox.json").write_text(json.dumps({"attempt_id": "a"}))
            mails = [dict(sequence=n, message_id="m" + str(n), author="o", kind="mail.message", body="M" * 12000,
                          phase=None) for n in (1, 2)]
            Path(command, ".inbox-start.json").write_text(json.dumps({"entries": mails, "last_sequence": 2}))
            with confined.channel(command, events):
                addendum = confined.prompt(True)
                self.assertNotIn("M" * 100, addendum)
                for delivered, prompt, expected in (
                        (None, "p" * 125839, "p" * 125839 + confined.prompt()),
                        (self.context(), "the turn's prompt", "the turn's prompt" + conversation.render(self.MEMBER) + addendum)):
                    with self.subTest(mail=delivered is not None, prompt=len(prompt)), \
                            mock.patch.object(claude_agent, "_handoff_context", return_value=delivered), \
                            mock.patch.object(claude_agent, "_report_operation", return_value=False), \
                            mock.patch.object(agent, "_context_bound", return_value=None), \
                            mock.patch.object(agent, "_provider_selection", return_value=None), \
                            mock.patch.object(agent, "_resume_plan", return_value=None), \
                            mock.patch.object(confined, "available", return_value=True), \
                            mock.patch.object(agent, "_bound_activity", side_effect=Reached), \
                            mock.patch.object(agent, "provider_argv", side_effect=lambda text: ["claude", text]) as made:
                        with self.assertRaises(Reached):
                            agent._provider({}, None, None, None, prompt=prompt)
                        made.assert_called_once_with(expected)
        # THE LAUNCH ITSELF: an injected runner sees the short prompt as the argument and stdin closed; the long one
        # on stdin, with no prompt operand.
        seen = []

        def run(argv, **options):
            seen.append((argv, options.get("stdin"), options.get("input")))
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        launched = claude_agent.ClaudeAgent(run=run)
        long_prompt = "q" * (conversation.MAX_ARGUMENT_BYTES + 1)
        for prompt in ("short", long_prompt):
            launched._run_provider(["claude", "--print", prompt], timeout=5)
        self.assertEqual(seen[0], (["claude", "--print", "short"], subprocess.DEVNULL, None))
        self.assertEqual(seen[1], (["claude", "--print"], None, long_prompt.encode()))
        # And a real child process reads it whole from stdin.
        real = claude_agent.ClaudeAgent()
        import sys
        script = "import sys; data = sys.stdin.buffer.read(); sys.stdout.write(str(len(data)))"
        with tempfile.TemporaryFile() as out:
            done = real._run_provider([sys.executable, "-I", "-c", script, long_prompt],
                                      timeout=60, stdout=out, stderr=subprocess.DEVNULL, track_invocation=False)
            out.seek(0)
            self.assertEqual(done.returncode, 0)
            self.assertEqual(out.read().decode(), str(len(long_prompt.encode())))

    def test_mail_posted_mid_turn_resumes_the_same_session_with_it_inline(self):
        import tempfile
        import claude_agent
        import worker_inbox as confined
        import worker_response
        body = mail.post_text(message("mid", "Late question: is v2 required?"), "in")
        entry = dict(sequence=1, message_id="work.post:mid", author=fixture.OWNER, kind="mail.message", body=body,
                     phase=None, origin={"kind": "mail", "work_id": WORK_A, "thread": mail.thread_name(THREAD),
                                         "team": OTHER, "message_id": _id("mid")})
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as patches:
            root = Path(temporary)
            command, events, response = [root / name for name in ("command", "events", "response")]
            for path in (command, events, response, response / "attachments"):
                path.mkdir()
            (command / ".inbox.json").write_text(json.dumps({"attempt_id": "attempt"}))
            (command / ".inbox-start.json").write_text(json.dumps({"entries": [], "last_sequence": 0}))
            patches.enter_context(confined.channel(str(command), str(events)))
            patches.enter_context(mock.patch.object(worker_response, "ROOT", str(response)))
            agent = claude_agent.ClaudeAgent()
            agent._seen = {"role": "implementation"}
            calls = []

            def run(argv, **kwargs):
                calls.append(argv)
                names = []
                if len(calls) == 1:
                    # THE MESSAGE ARRIVES WHILE THE TURN RUNS: published into this attempt's exchange.
                    (command / ".inbox-1.json").write_text(json.dumps({"attempt_id": "attempt", "entry": entry}))
                else:
                    page = confined.fetch(0)
                    self.assertEqual(page["entries"][0]["kind"], "mail.message")
                    report = dict(last_sequence_read=page["last_sequence"], last_ruling_sequence_read=0,
                                  entries=[dict(sequence=1, disposition="applied", reason="answered in the code")])
                    (response / confined.CATCHUP_ATTACHMENT).write_text(json.dumps(report))
                    names.append(confined.CATCHUP_ATTACHMENT)
                (response / "response.json").write_text(json.dumps(dict(schema=worker_response.SCHEMA, outcome="proposal",
                                                                        body={}, attachments=names)))
                return 0, json.dumps(dict(type="result", subtype="success", is_error=False,
                                          session_id="session-1")).encode(), False
            for name, value in (("_context_bound", None), ("_provider_selection", None), ("_bound_activity", None),
                                ("_revalidated_environment", {})):
                patches.enter_context(mock.patch.object(agent, name, return_value=value))
            patches.enter_context(mock.patch.object(agent, "provider_argv",
                                                    side_effect=lambda prompt: ["claude", "--print", "--output-format",
                                                                                "json", prompt]))
            patches.enter_context(mock.patch.object(agent, "_ran_provider", side_effect=run))
            result = agent._provider({}, str(root), None, {}, prompt="task", outcomes=("proposal", "request"))
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(calls), 2)
            self.assertIn("--resume", calls[1])
            self.assertIn("session-1", calls[1])
            self.assertIn("Late question: is v2 required?", calls[1][-1])


class StatusHolds(TestCase):
    """Plan 3.3 and the launch hold through the one status classifier."""

    def job(self, **mail_facts):
        stage = {"stage_id": "job-a/review", "kind": "review", "attempt_id": "rev-1", "work_id": WORK_A,
                 "state": "completed"}
        return {"job_id": "job-a", "stages": [stage], "mail": mail_facts}

    def test_unhandled_and_held_launch_are_decisions_with_their_exits(self):
        from tools import job_observation
        waiting = [{"message_id": _id("s1"), "thread_id": THREAD, "team": OTHER, "sequence": 4}]
        replace = mail_delivery.replace_exit("job-a", WORK_A, "<instance>")
        job = self.job(unhandled=waiting, exits=[replace] + mail_delivery.unhandled_exits(WORK_A, [_id("s1")], "<instance>"))
        actions = job_observation.decision_actions(job, [])
        self.assertEqual([one["phase"] for one in actions], ["mail", "mail"])
        self.assertTrue(all(one["verbatim"] and one["decisive"] for one in actions))
        self.assertIn("arrived during the Run and was not handled", actions[0]["reason"])
        self.assertIn("replace-run", actions[0]["command"])
        self.assertIn("mail settle " + _id("s1"), actions[1]["command"])
        record = {"job_id": "job-a", "stage_id": "job-a/implementation", "attempt_id": "rev-1", "bytes": 70000,
                  "limit": 65536, "threads": [{"thread_id": THREAD, "team": OTHER}]}
        # RULE D for the close exit: offered only where `mail send` would find this instance's mail and the team.
        for found, labels, note in ((None, ["setup", "cancel"], "Mail is not set up"),
                                    ({OTHER: False}, ["cancel"], "Team " + OTHER + " is not registered"),
                                    ({OTHER: True}, ["close", "cancel"], "")):
            with self.subTest(peers=found):
                exits = mail_delivery.held_exits(record, WORK_A, "<instance>", found)
                self.assertEqual([one["label"] for one in exits], labels)
                self.assertEqual(mail_delivery.unclosable(record, found).strip()[:len(note)], note)
                held = self.job(held=dict(record, reason=mail_delivery.TOO_LONG, exits=exits,
                                          note=mail_delivery.unclosable(record, found).strip()))
                actions = job_observation.decision_actions(held, [])
                self.assertEqual([one["phase"] for one in actions], ["job-a/implementation"] * len(labels))
                self.assertIn(mail_delivery.TOO_LONG, actions[0]["reason"])
                self.assertIn(note, actions[0]["reason"])
                self.assertIn("job cancel " + WORK_A + " --run job-a", actions[-1]["command"])
                if "close" in labels:
                    self.assertIn("--closes", actions[0]["command"])
                if "setup" in labels:
                    self.assertIn("mail setup --instance", actions[0]["command"])


class LaunchDelivery(Posting, composed_fixture.HandoffJobCase):
    """Plan 3.1 and 3.4 over the composed serving deployment and the actual workload."""

    def poster(self):
        held = self.authority()
        return held

    def test_every_attempt_is_delivered_the_conversation_and_mail_mid_turn_reaches_the_exchange(self):
        import worker_inbox as confined
        from baton_v12.job_manager import episodes
        authority = self.poster()
        early = message("e2e-1", "Before you start: keep the v1 field names.")
        self.record_mail(authority, self.work, early)
        held = self.started()
        delivered = native_handoffs.delivered_of(held.control, held.attempt_id)
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [early["message_id"]])
        from tools.single_worker import HANDOFF_DOCUMENT
        published = json.loads(Path(held.roots["inputs"], HANDOFF_DOCUMENT).read_bytes())
        self.assertEqual(published["conversation"], delivered["conversation"])
        live = episodes.live_of(held.job, "job-a/implementation")
        original, seen = self.provider, []

        def provider(*args, **kwargs):
            invoke = original(*args, **kwargs)

            def run(argv, **options):
                import claude_agent
                if argv[0] == claude_agent.PROVIDER_PROGRAM and not seen:
                    late = message("e2e-2", "Mid-turn: also log the totals.")
                    self.record_mail(authority, self.work, late)
                    held.composed._inbox_tick()
                    delivery = self.worker_of(held.composed, "implementation")._adopted(
                        dict(live, job_id="job-a", kind="implementation")).exchange
                    page = confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)
                    mails = [one for one in page["entries"] if one["kind"] == "mail.message"]
                    seen.append(mails)
                return invoke(argv, **options)
            return run
        with mock.patch.object(self, "provider", provider):
            self.assertEqual(self.turn(held.control, "implementation", held.attempt_id, held.roots,
                                       edits={"harness.py": "print('mail delivered')\n"}), 0)
        self.assertIn("Before you start: keep the v1 field names.", self.prompts[0])
        self.assertIn("NOT owner guidance", self.prompts[0])
        [mails] = seen
        self.assertEqual([one["origin"]["message_id"] for one in mails][-1], _id("e2e-2"))
        self.assertIn("Mid-turn: also log the totals.", mails[-1]["body"])
        # 09W: the recorded exchange (the TUI's Messages tags) says the attempt got the early mail at launch and the
        # late one published during its turn.
        from baton_v12.job_manager import run_progress
        [attempt] = [one for stage in run_progress.exchange(held.job, held.control, "job-a")["stages"]
                     for one in stage["attempts"] if one["attempt_id"] == held.attempt_id]
        self.assertEqual(attempt["delivered"], [early["message_id"]])
        self.assertIn(_id("e2e-2"), attempt["published"])
        self.assertIsInstance(attempt["handled"], list)

    def test_a_held_stage_gets_the_mail_at_its_next_launch(self):
        held = self.yielded()
        authority = self.poster()
        waiting = message("held-1", "While you wait: the answer may change the schema.")
        self.record_mail(authority, self.work, waiting)
        self.answered(held)
        self.resumed(held)
        delivered = native_handoffs.delivered_of(held.control, held.resumed)
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [waiting["message_id"]])
        self.assertIsNotNone(delivered.get("continuation"))
        before = native_handoffs.delivered_of(held.control, held.attempt_id)
        self.assertNotIn("conversation", before)

    def test_a_conversation_over_the_bound_is_held_at_launch_as_a_decision_with_exits(self):
        from baton_v12.job_manager import reading
        from baton_v12.job_manager import status as projected_status
        from baton_v12.job_manager import sweep as tick
        from tests.job_manager import fixtures as job_fixtures
        from tools import job_observation
        authority = self.poster()
        for number in range(5):
            self.record_mail(authority, self.work, message("big-" + str(number), str(number) * 14000))
        from tests.job_manager.fixtures import admitted_submit as submit_jobs
        job, control, serving = self.serving()
        submit_jobs(job, self.submission)
        self.template_job(job)
        for _ in range(8):
            tick(job, serving, now=job_fixtures.NOW)
        # 09S: the conversation's rendering alone is over the prompt bound, so no worker could launch it: held at
        # preparation (`hold_unlaunchable`), before any runtime, the prompt's own size unknown (never assembled).
        [record] = mail_delivery.held_of(job, "job-a")
        self.assertIsNone(record["bytes"])
        self.assertEqual(record["limit"], conversation.MAX_PROMPT_BYTES)
        self.assertIsNone(native_handoffs.delivered_of(control, record["attempt_id"]))
        document = projected_status(job, reading._ReadOnly(control), observed_at=job_fixtures.NOW)
        [run] = document["jobs"]
        self.assertEqual(run["mail"]["held"]["attempt_id"], record["attempt_id"])
        view = job_observation.job_view(document, run)
        self.assertEqual(view["headline"], "DECISION", view)
        facts = " ".join(view["phases"][0]["facts"])
        self.assertIn(mail_delivery.TOO_LONG, facts)
        # This fixture's instance has no mail set up: `mail setup`, never a `mail send` that would refuse.
        self.assertEqual([one["label"] for one in run["mail"]["held"]["exits"]], ["setup", "cancel"])
        self.assertIn("mail setup --instance", facts)
        self.assertIn("job cancel", facts)
        self.assertIn("unknown bytes, over its 65536-byte bound", facts)
        # A closing summary makes the next attempt's conversation fit.
        summary = message("big-summary", "Summary of the five parts: agreed.", direction="out", closes=True)
        self.record_mail(authority, self.work, summary, "out")
        member = mail_delivery.conversation(job, authority, "job-a")
        self.assertEqual(conversation.message_ids(member), [summary["message_id"]])
        # A historical hold of an attempt that is no longer current is not published (raw and text agree).
        with mock.patch.object(mail_delivery, "held_of", return_value=[dict(record, attempt_id="older-attempt")]):
            document = projected_status(job, reading._ReadOnly(control), observed_at=job_fixtures.NOW)
            [run] = document["jobs"]
            self.assertNotIn("held", run.get("mail", {}))


class ReadyHold(Posting, traversal.ComposedOneJobCase):
    """Plan 3.3 end to end: an accepted Run with an unhandled message is not READY; `mail settle` clears it. The
    composed one-Job fixture with its Job's own implementation and review only (no managed integration stage), so
    an accepted Run reads INTEGRATE."""

    REPORT = traversal.TheComposedJobTraversesReviewAndAcceptance.REPORT
    reviewed = traversal.TheComposedJobTraversesReviewAndAcceptance.reviewed

    def setUp(self):
        super().setUp()
        from tests.job_manager import fixtures as job_fixtures
        [held] = self.submission["jobs"]
        held["stages"] = [one for one in held["stages"] if one["kind"] != "integration"]
        self.with_mailbox()

    def test_mail_before_the_verdict_holds_ready_settle_clears_it_and_later_mail_does_not(self):
        from baton_v12.authority import Authority
        from baton_v12.job_manager import job_integration, reading
        from baton_v12.job_manager import status as projected_status
        from tests.job_manager import fixtures as job_fixtures
        from tools import job_observation
        held = self.reviewed()
        authority = Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
        self.addCleanup(authority.dispose)
        run_id = self.RUN_UUID
        # RECORDED ON THE JOB AFTER THE REVIEWER'S TURN AND BEFORE ITS VERDICT, published by no inbox tick: the
        # verdict boundary (`mail_delivery.at_verdict`, at the review's accepted ending) is what counts it.
        question = message("ready-1", "Did you keep the old endpoint?")
        self.record_mail(authority, self.work, question)
        self.drive(held.job, held.composed, "review", "completed")
        from baton_v12.worker_manager import review_cycles
        [recorded] = review_cycles.verdict_cutoffs_for_attempt(held.control, held.review)
        self.assertEqual(mail_delivery.cutoff(held.job, held.control, run_id), recorded)

        def view():
            document = projected_status(held.job, reading._ReadOnly(held.control), observed_at=job_fixtures.NOW)
            run = next(one for one in document["jobs"] if one["job_id"] == run_id)
            return run, job_observation.job_view(document, run)
        run, after = view()
        self.assertEqual([one["message_id"] for one in run["mail"]["unhandled"]], [question["message_id"]])
        self.assertEqual(after["headline"], "DECISION", after["headline_reason"])
        facts = " ".join(after["phases"][0]["facts"])
        self.assertIn("arrived during the Run and was not handled", facts)
        self.assertIn("mail settle " + question["message_id"], facts)
        # RULE D: `job replace-run` is offered only where it would admit the Run now -- this fixture's Run is not the
        # Authority's current selection, so the command would refuse and the exit is not offered.
        self.assertNotIn("replace-run", facts)
        document = projected_status(held.job, reading._ReadOnly(held.control), observed_at=job_fixtures.NOW)
        mail_delivery.exits_now(document, held.job, held.control, authority)
        run = next(one for one in document["jobs"] if one["job_id"] == run_id)
        self.assertEqual([one["label"] for one in run["mail"]["exits"]], ["settle"])
        # THE ACCEPTED CANDIDATE ITSELF IS HELD (review r1 C-b): `job finish` and the import read it there.
        with self.assertRaises(ContractRefusal) as refused:
            job_integration.accepted_candidate(held.job, run_id, reading._ReadOnly(held.control), held.control)
        self.assertEqual([one["label"] for one in refused.exception.exits], ["settle"])
        verdict = job_integration.accepted_candidate(held.job, run_id, reading._ReadOnly(held.control), held.control,
                                                     mail=False)[1]
        actor = {"participant": fixture.OWNER, "principal": "owner-principal"}
        with self.assertRaisesRegex(ContractRefusal, "arrived during the Run and was not handled"):
            job_integration.record(held.job, run_id, candidate=verdict["head_object"],
                                   target={"commit": "a" * 40, "tree": "b" * 40}, actor=actor,
                                   operations=reading._ReadOnly(held.control), control=held.control)
        mail_delivery.settle(held.job, run_id, question["message_id"], "answered by phone")
        run, settled = view()
        self.assertNotIn("mail", run)
        self.assertEqual(settled["headline"], job_observation.READY_FOR_INTEGRATION, settled["headline_reason"])
        # MAIL AFTER THE VERDICT goes to the Job's next Run and never holds this accepted one.
        late = message("ready-2", "Another thought, after your review.")
        self.record_mail(authority, self.work, late)
        worker_inbox.read(held.job, authority, run_id)
        run, later = view()
        self.assertNotIn("mail", run)
        self.assertEqual(later["headline"], job_observation.READY_FOR_INTEGRATION, later["headline_reason"])
        mail_delivery.require_handled(held.job, held.control, run_id)


    def test_rule_c_mail_before_the_acceptance_commits_is_this_runs_and_after_it_the_next_runs(self):
        """RULE C, ONE TABLE: which mail belongs to this Run is decided once, by the review's acceptance itself (09T:
        the cutoff is recorded in the verdict's own transaction). A message recorded before it -- before the ending,
        as the ending begins, as the verdict is being recorded -- belongs to this Run and holds READY; one recorded
        after it -- right after the acceptance commits (where the cutoff used to be read), during the ending's
        cleanup, or before a recovery re-enters the ending -- belongs to the Job's next Run."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import review_driver
        from baton_v12.worker_manager import review_cycles
        held = self.reviewed()
        authority = Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
        self.addCleanup(authority.dispose)
        run_id = self.RUN_UUID
        before = message("race-before", "Recorded before the ending.")
        self.record_mail(authority, self.work, before)
        racing = message("race-ending", "Recorded as the ending begins.")
        verdict = message("race-verdict", "Recorded while the verdict is being recorded.")
        between = message("race-between", "Recorded right after the acceptance committed.")
        cleanup = message("race-cleanup", "Recorded during the ending's cleanup, after the acceptance committed.")
        ending, recording, cleaning = (review_driver.end_review_from_result, review_cycles.record_verdict,
                                       review_driver.authorize_cleanup)

        def ended(*args, **kwargs):
            self.record_mail(authority, self.work, racing)
            return ending(*args, **kwargs)

        def recorded(*args, **kwargs):
            self.record_mail(authority, self.work, verdict)
            answer = recording(*args, **kwargs)
            self.record_mail(authority, self.work, between)
            return answer

        def cleaned(*args, **kwargs):
            if mail_delivery.cutoff(held.job, held.control, run_id) is None:
                raise AssertionError("the cutoff is recorded with the acceptance, before the ending's cleanup")
            self.record_mail(authority, self.work, cleanup)
            return cleaning(*args, **kwargs)
        with mock.patch.object(review_driver, "end_review_from_result", ended), \
                mock.patch.object(review_cycles, "record_verdict", recorded), \
                mock.patch.object(review_driver, "authorize_cleanup", cleaned):
            self.drive(held.job, held.composed, "review", "completed")
        waiting = lambda: [one["message_id"] for one in mail_delivery.unhandled(held.job, held.control, run_id)]
        recorded_ids = [row["message_id"] for row in mail.records(authority.work_discussion(self.work))[mail.thread_name(THREAD)]]
        self.assertEqual(recorded_ids, [one["message_id"] for one in (before, racing, verdict, between, cleanup)])
        worker_inbox.read(held.job, authority, run_id)
        self.assertEqual(waiting(), [one["message_id"] for one in (before, racing, verdict)])
        cutoff = mail_delivery.cutoff(held.job, held.control, run_id)
        # A RECOVERY re-entering the ending after more mail changes nothing: the verdict replays its recorded cutoff.
        late = message("race-recovery", "Recorded before a recovery re-enters the ending.")
        self.record_mail(authority, self.work, late)
        worker_inbox.read(held.job, authority, run_id)
        self.assertEqual(mail_delivery.cutoff(held.job, held.control, run_id), cutoff)
        self.assertEqual(waiting(), [one["message_id"] for one in (before, racing, verdict)])


class EveryOfferedExitRuns(Posting, TestCase):
    """RULE D, over a really installed, serving instance (`test_parked_work_nomination.JoinedNomination`, as
    `test_provider_resume` drives it): every exit a mail hold offers is run verbatim through the installed command
    and is accepted; an exit whose command would refuse is not offered. SIMULATED: the scripted workers (no
    provider), and the messages are recorded on the Work as `mail receive` records them."""

    def installed(self):
        import tempfile
        from tests.tools.test_parked_work_nomination import JoinedNomination
        case = JoinedNomination("runTest")
        self.addCleanup(case.doCleanups)
        case.setUp()
        home = tempfile.mkdtemp(dir=case.root)
        environ = mock.patch.dict(os.environ, {"HOME": home, "XDG_CONFIG_HOME": os.path.join(home, "xdg")})
        environ.start()
        self.addCleanup(environ.stop)
        self.case, self.held = case, case.deployment()
        case.capture_pair()
        self.first = case.start()
        case.adopted(self.held)
        self.work = self.first["work_id"]
        self.with_mailbox()
        return case, self.held

    def post(self, document, direction="in"):
        from baton_v12.authority import Authority
        with Authority.open(self.case.owned["authority_store"]) as authority:
            self.record_mail(authority, self.work, document, direction, owner=self.case.owner)

    def status(self, job_id):
        from baton_v12.job_manager import reading
        from tests.tools.test_connected_startup import fixtures
        from tools import job_observation
        owned = self.case.owned
        document = reading.read_status(owned["job_store"], authority_uuid=owned["authority_uuid"], incarnation="probe",
                                       clock=lambda: fixtures.NOW, control_store=owned["control_store"],
                                       authority_store=owned["authority_store"])
        run = next(one for one in document["jobs"] if one["job_id"] == job_id)
        return run, job_observation.decision_actions(run, [])

    def view(self, job_id):
        from baton_v12.job_manager import reading
        from tests.tools.test_connected_startup import fixtures
        from tools import job_observation
        owned = self.case.owned
        document = reading.read_status(owned["job_store"], authority_uuid=owned["authority_uuid"], incarnation="probe",
                                       clock=lambda: fixtures.NOW, control_store=owned["control_store"],
                                       authority_store=owned["authority_store"])
        return job_observation.job_view(document, next(one for one in document["jobs"] if one["job_id"] == job_id))

    def run_exit(self, one, **fill):
        import contextlib
        from tools import stack_command
        words = {"<new-uuid>": str(uuid.uuid4()), "<reason>": "the owner's statement", **fill}
        argv = [words.get(word, word) for word in one["command"]]
        self.assertEqual(argv[argv.index("--instance") + 1], self.case.selector)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv[1:])
        self.assertEqual(code, 0, " ".join(argv) + "\n" + err.getvalue() + out.getvalue())
        return out.getvalue()

    def test_an_unhandled_hold_offers_settle_and_replace_and_each_runs(self):
        from baton_v12.worker_manager import review_cycles
        from tools import job_observation
        case, held = self.installed()
        old = case.driven(held, case.job)
        self.assertEqual(case.turn(held, "implementation", old["attempt_id"], case.job), 0)
        review = case.driven(held, case.job, kind="review")
        reviewer = case.worker_of(held["composed"], "review")
        attachment = review_cycles.review_for_attempt(held["control"], attempt_id=review["attempt_id"],
                                                      generation=reviewer.stage.deployment.generation_of(review["attempt_id"]))
        checkpoint = review_cycles.checkpoint_of(held["control"], attachment["checkpoint_id"])
        case._judging = case.reviewing_agent(checkpoint["evidence"], verdict="accepted")
        first, second = message("d-1", "Is the old endpoint kept?"), message("d-2", "And the v1 names?")
        for one in (first, second):
            self.post(one)
        self.assertEqual(case.turn(held, "review", review["attempt_id"], case.job), 0)
        case._judging = None
        case.driven(held, case.job, kind="review", want="completed")
        run, actions = self.status(case.job)
        self.assertEqual([one["label"] for one in run["mail"]["exits"]], ["replace", "settle", "settle"])
        self.assertEqual(len([one for one in actions if one["phase"] == "mail"]), 3)
        # THE SETTLE EXIT RUNS: it settles its one message; the other stays held with both exits.
        self.run_exit(run["mail"]["exits"][1])
        run, actions = self.status(case.job)
        self.assertEqual([one["message_id"] for one in run["mail"]["unhandled"]], [second["message_id"]])
        self.assertEqual([one["label"] for one in run["mail"]["exits"]], ["replace", "settle"])
        # THE REPLACE EXIT RUNS: a successor Run. Until it supersedes the predecessor, the predecessor keeps its hold
        # and its DECISION (integration would still refuse it), names the replacement, and offers settle alone.
        successor = json.loads(self.run_exit(run["mail"]["exits"][0]))["run_id"]
        run, actions = self.status(case.job)
        self.assertEqual([one["message_id"] for one in run["mail"]["unhandled"]], [second["message_id"]])
        self.assertEqual(run["mail"]["replacement"]["run_id"], successor)
        self.assertEqual([one["label"] for one in run["mail"]["exits"]], ["settle"])
        mailed = [one for one in actions if one["phase"] == "mail"]
        self.assertEqual(len(mailed), 1)
        self.assertIn("replacement Run " + successor, mailed[0]["reason"])
        view = self.view(case.job)
        self.assertNotEqual(view["headline"], job_observation.READY_FOR_INTEGRATION, view["headline_reason"])
        self.assertEqual(view["headline"], "DECISION", view["headline_reason"])
        # 09T (C-c): SETTLING THE LAST MESSAGE DOES NOT MAKE IT READY while the replacement is pending: integration
        # still refuses it (`run_replacement.pending`, the one predicate both read), so status stays DECISION, names
        # the replacement and offers its withdrawal.
        self.run_exit(run["mail"]["exits"][0])
        run, actions = self.status(case.job)
        self.assertNotIn("unhandled", run["mail"])
        self.assertEqual(run["mail"]["replacement"]["run_id"], successor)
        self.assertEqual([one["label"] for one in run["mail"]["replacement"]["exits"]], ["withdraw"])
        self.assertEqual(run["mail"]["replacement"]["exits"][0]["command"][1:3], ["job", "withdraw-replacement"])
        held_by = [one for one in actions if one["phase"] == "replacement"]
        self.assertEqual(len(held_by), 1, actions)
        self.assertIn("replacement Run " + successor, held_by[0]["reason"])
        view = self.view(case.job)
        self.assertEqual(view["headline"], "DECISION", view["headline_reason"])
        from baton_v12.job_manager import job_integration, reading, run_replacement
        jobs = held["jobs"]
        self.assertIsNotNone(run_replacement.pending(jobs._connection, case.job))
        with self.assertRaisesRegex(ContractRefusal, "fenced by replacement reservation"):
            job_integration.accepted_candidate(jobs, case.job, reading._ReadOnly(held["control"]), held["control"])
        new = case.driven(held, successor)
        delivered = native_handoffs.delivered_of(held["control"], new["attempt_id"])
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [first["message_id"], second["message_id"]])
        # Raw and text status agree after the replacement: neither shows the predecessor's hold.
        run, actions = self.status(case.job)
        self.assertNotIn("mail", run)
        self.assertEqual([one for one in actions if one["phase"] == "mail"], [])

    def held_launch(self):
        case, held = self.installed()
        for number in range(4):  # 09S: under the host's pre-check, so the launch reaches its worker
            self.post(message("big-" + str(number), str(number) * 14000))
        # 09S: the worker measures the complete prompt and refuses the launch; the host holds the Run on that. This
        # instance's turn is the scripted workload, so the refusal is SIMULATED as `claude_agent` raises it (its
        # real assembly and measurement: `WorkerMeasuresTheMailBound`, `TheHostHoldsTheWorkersRefusal`).
        import claude_agent
        import fault_detail
        started = case.driven(held, case.job)
        agent = case.agent()
        refusal = claude_agent.TaskRefusal(conversation.too_long(75302), reason_code=fault_detail.MAIL_PROMPT)
        with mock.patch.object(case, "agent", return_value=agent), mock.patch.object(agent, "work", side_effect=refusal):
            self.assertNotEqual(case.turn(held, "implementation", started["attempt_id"], case.job), 0)
        case.ticked(held, rounds=2)
        run, actions = self.status(case.job)
        self.assertIn("held", run["mail"], run.get("mail"))
        return case, held, run

    def test_a_launch_hold_offers_only_exits_that_run_and_each_runs(self):
        """RULE D, one table over the real instance: with no mail set up the hold offers `mail setup` and cancel;
        set up, with the other team unregistered, cancel alone (its words name the other team's `mail setup`);
        with the other team registered, close and cancel. Each offered exit is run."""
        case, held, run = self.held_launch()
        labels = lambda run: [one["label"] for one in run["mail"]["held"]["exits"]]
        self.assertEqual(labels(run), ["setup", "cancel"])
        _, actions = self.status(case.job)
        self.assertIn("Mail is not set up", actions[0]["reason"])
        self.run_exit(run["mail"]["held"]["exits"][0], **{"<team>": "team-a", "<project>": case.creation_project})
        run, actions = self.status(case.job)
        self.assertEqual(labels(run), ["cancel"])
        self.assertIn("Team " + OTHER + " is not registered", actions[0]["reason"])
        from tests.tools.test_mail_send import MailCase
        case.config_root = os.path.join(os.environ["XDG_CONFIG_HOME"], "baton")
        MailCase.other_team(case, OTHER)
        run, actions = self.status(case.job)
        self.assertEqual(labels(run), ["close", "cancel"])
        exits = {one["label"]: one for one in run["mail"]["held"]["exits"]}
        summary = os.path.join(case.root, "summary.txt")
        Path(summary).write_text("Summary of the five parts: agreed.")
        self.run_exit(exits["close"], **{"<summary-subject>": "Summary", "<summary-file>": summary})
        member = mail_delivery.conversation(held["jobs"], held["composed"].authority, case.job)
        self.assertEqual(len(conversation.message_ids(member)), 1)
        # CANCEL runs. The cancelled Run owes no mail hold; the owner's next step, `job replace-run`, is then admitted
        # and its successor's first attempt is delivered the conversation as it now stands (the summary), and fits.
        # 09S: the refused launch had started its runtime, so the cancellation also carries its absence proof to the
        # Work's runtime-quiescence gate.
        self.run_exit(exits["cancel"])
        case.ticked(held, rounds=3)
        run, actions = self.status(case.job)
        self.assertNotIn("mail", run)
        self.assertEqual([one for one in actions if one["phase"] == "mail"], [])
        successor = json.loads(self.run_exit(mail_delivery.replace_exit(case.job, self.work, case.selector)))["run_id"]
        new = case.driven(held, successor)
        delivered = native_handoffs.delivered_of(held["control"], new["attempt_id"])
        self.assertEqual(conversation.message_ids(delivered["conversation"]), conversation.message_ids(member))


from tests.tools import test_mail_intake as intake  # noqa: E402


class SettleCommand(intake.IntakeCase):
    """`mail settle MSG --job J --reason TEXT` over one really installed fixture instance (plan 3.3)."""

    def test_settle_records_the_owners_statement_once_and_refuses_what_it_cannot_settle(self):
        document = self.arrive(body="Is the old endpoint kept?")
        self.receive()
        [work] = self.where(document)
        request = str(uuid.uuid4())
        said = self.run_mail("settle", document["message_id"], "--job", work, "--reason", "answered on the call",
                             "--request-id", request)
        self.assertIn("settled message " + document["message_id"], said)
        posts = self.posts(work, document["thread_id"])
        text = mail.settle_text(document["thread_id"], document["message_id"], "answered on the call")
        self.assertEqual(len([one for one in posts if one["body"] == text]), 1)
        # Mail turn state is unchanged: a settle post is no mail record.
        self.assertEqual(len([one for one in self.rows(work, document["thread_id"]) if one]), 1)
        # A rerun under the same id replays; other operands under it are refused.
        self.run_mail("settle", document["message_id"], "--job", work, "--reason", "answered on the call",
                      "--request-id", request)
        self.assertEqual(len(self.posts(work, document["thread_id"])), len(posts))
        refused = self.refused("settle", document["message_id"], "--job", work, "--reason", "another reason",
                               "--request-id", request)
        self.assertIn(request, str(refused))
        unknown = self.refused("settle", str(uuid.uuid4()), "--job", work, "--reason", "r", "--request-id",
                               str(uuid.uuid4()))
        self.assertIn("holds no received message", str(unknown))
        self.assertTrue(unknown.exits)
        # Review r1 EDGE: each refusal's retry words are built whole (no duplicate-keyword TypeError).
        for argv, said in ((("--job", work, "--reason", "r", "--request-id", "not-a-uuid"), "is not a UUID"),
                           (("--job", "no-such-job", "--reason", "r", "--request-id", str(uuid.uuid4())), "Nothing was settled"),
                           (("--job", work, "--reason", "r" * 20000, "--request-id", str(uuid.uuid4())), "settle reason")):
            with self.subTest(argv=argv):
                refusal = self.refused("settle", document["message_id"], *argv)
                self.assertIn(said, str(refusal))
                self.assertTrue(refusal.exits)
        self.assertIn("mail.message", __import__("worker_inbox").INSTRUCTIONS)



class WorkerMeasuresTheMailBound(TestCase):
    """09S (copilot ruling 2026-12-23): the 64 KiB bound of a launch carrying mail is the WORKER's, measured on the
    exact complete prompt it assembles -- task, conversation, inbox section with its instructions (and, where they
    apply, stage lines, receipt, correction and label) -- immediately before the provider would start. REAL: the
    `claude_agent` adapter's own turn and inbox reader; SIMULATED: the provider argv seam stops the turn at the launch
    (`_bound_activity`), so no process is started."""

    MEMBER = WorkerRendering.MEMBER

    def setUp(self):
        import tempfile
        import claude_agent
        import worker_inbox as confined
        self.claude_agent, self.confined = claude_agent, confined
        root = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, root)
        self.command, self.events = os.path.join(root, "command"), os.path.join(root, "events")
        os.mkdir(self.command), os.mkdir(self.events)
        Path(self.command, ".inbox.json").write_text(json.dumps({"attempt_id": "a"}))
        notes = [dict(sequence=n, message_id="n" + str(n), author="o", kind="main.ruling", body="An owner note.",
                      phase=None) for n in (1, 2)]
        Path(self.command, ".inbox-start.json").write_text(json.dumps({"entries": notes, "last_sequence": 2}))

    def context(self, member):
        return {"schema": native_handoffs.CONTEXT_SCHEMA, "role": "implementation", "job_id": "job-a",
                "conversation": member}

    def turn(self, task, prompt, delivered):
        """One real `_provider` turn: "launched" when it reached the launch, else the refusal it raised."""
        agent = self.claude_agent.ClaudeAgent()
        agent._seen = {"role": "implementation"}

        class Reached(Exception):
            pass
        with self.confined.channel(self.command, self.events), \
                mock.patch.object(self.claude_agent, "_handoff_context", return_value=delivered), \
                mock.patch.object(self.claude_agent, "_report_operation", return_value=False), \
                mock.patch.object(agent, "_context_bound", return_value=None), \
                mock.patch.object(agent, "_turn_correction", return_value=(None, None)), \
                mock.patch.object(agent, "_provider_selection", return_value=None), \
                mock.patch.object(agent, "_resume_plan", return_value=None), \
                mock.patch.object(agent, "_bound_activity", side_effect=Reached), \
                mock.patch.object(agent, "provider_argv", side_effect=lambda text: ["claude", text]) as made:
            try:
                agent._provider(task, None, None, None, prompt=prompt)
            except Reached:
                return "launched", made.call_args.args[0]
            except self.claude_agent.TaskRefusal as refusal:
                return refusal, made.call_args.args[0]
        self.fail("the turn neither launched nor refused")

    def test_exactly_64_kib_of_complete_prompt_launches_and_one_byte_more_is_refused_by_reason(self):
        import fault_detail
        tail = conversation.render(self.MEMBER)
        with self.confined.channel(self.command, self.events):
            tail += self.confined.prompt(True)
        bound = conversation.MAX_PROMPT_BYTES
        base = "p" * (bound - len(tail.encode()))
        answer, sent = self.turn({}, base, self.context(self.MEMBER))
        self.assertEqual(answer, "launched")
        self.assertEqual(len(sent.encode()), bound)
        self.assertIn("An owner note.", sent)  # the inbox section, with its instructions, is measured too
        refused, sent = self.turn({}, base + "p", self.context(self.MEMBER))
        self.assertIsInstance(refused, self.claude_agent.TaskRefusal)
        self.assertEqual(len(sent.encode()), bound + 1)
        self.assertEqual(fault_detail.reason_member(refused), {"reason_code": fault_detail.MAIL_PROMPT})
        self.assertEqual(str(refused), conversation.too_long(bound + 1))
        self.assertEqual(conversation.too_long_bytes(fault_detail.exception_detail(refused)[1]), bound + 1)
        self.assertIsNone(conversation.too_long_bytes("conversation too long, said otherwise"))

    def test_a_launch_without_mail_is_never_measured(self):
        for size in (conversation.MAX_PROMPT_BYTES + 1, 200000):
            with self.subTest(prompt_bytes=size):
                answer, sent = self.turn({}, "p" * size, None)
                self.assertEqual(answer, "launched")
                self.assertTrue(sent.startswith("p" * size))

    def test_the_reviewers_reproduction_four_mail_messages_and_a_long_task_is_refused_before_the_provider(self):
        """Review r4 item 8: four 14,000-byte messages and a 14,800-byte task. The assignment context (what the host
        used to measure) fits; the complete prompt the worker assembles does not, so nothing is launched."""
        member = {"threads": [{"thread_id": THREAD, "team": OTHER, "records": [
            dict(record=dict(self.MEMBER["threads"][0]["records"][0]["record"], message_id=_id("r4-" + str(n))),
                 header="Subject: part " + str(n) + "\nFrom team-b to team-a", body=str(n) * 14000)
            for n in range(4)]}]}
        context = self.context(member)
        self.assertLessEqual(len(native_handoffs.context_bytes(context)), conversation.MAX_PROMPT_BYTES)
        task = {"instructions": "t" * 14800, "verification": ["python3", "harness.py"]}
        refused, sent = self.turn(task, None, context)
        self.assertIsInstance(refused, self.claude_agent.TaskRefusal)
        self.assertGreater(len(sent.encode()), conversation.MAX_PROMPT_BYTES)
        self.assertEqual(str(refused), conversation.too_long(len(sent.encode())))
        self.assertTrue(sent.startswith(self.claude_agent._prompt(task)))


class TheHostHoldsTheWorkersRefusal(Posting, composed_fixture.HandoffJobCase):
    """09S end to end over the composed serving deployment and the actual workload (provider simulated): a launch
    whose assignment context fits but whose complete prompt -- with the phase-start inbox section -- does not is
    refused by its worker before any provider process, and the host holds the Run as the DECISION with its exits."""

    def test_a_prompt_over_the_bound_with_a_context_under_it_is_held_as_a_decision_with_exits(self):
        from baton_v12.job_manager import reading
        from baton_v12.job_manager import status as projected_status
        from baton_v12.job_manager import sweep as tick
        from tests.job_manager import fixtures as job_fixtures
        from tools import job_observation
        authority = self.authority()
        for number in range(4):
            self.record_mail(authority, self.work, message("r3-" + str(number), str(number) * 14000))
        for number in range(40):  # review r3 item 8's shape: owner posts that reach the prompt's inbox section
            self.owner_post(authority, self.work, "Owner note " + str(number) + ": " + "n" * 300, "note-" + str(number))
        held = self.started()
        job, control, serving = held.job, held.control, held.composed
        delivered = native_handoffs.delivered_of(control, held.attempt_id)
        self.assertLessEqual(len(native_handoffs.context_bytes(delivered)), conversation.MAX_PROMPT_BYTES)
        self.assertNotEqual(self.turn(control, "implementation", held.attempt_id, held.roots), 0)
        self.assertEqual(self.prompts, [])  # no provider process was started
        self.assertEqual(mail_delivery.held_of(job, "job-a"), [])  # nothing is held before the worker refused
        for _ in range(2):
            tick(job, serving, now=job_fixtures.NOW)
        [record] = mail_delivery.held_of(job, "job-a")
        self.assertEqual(record["attempt_id"], held.attempt_id)
        self.assertGreater(record["bytes"], conversation.MAX_PROMPT_BYTES)
        self.assertEqual(record["limit"], conversation.MAX_PROMPT_BYTES)
        self.assertEqual(record["threads"], [dict(thread_id=THREAD, team=OTHER)])
        document = projected_status(job, reading._ReadOnly(control), observed_at=job_fixtures.NOW)
        [run] = document["jobs"]
        view = job_observation.job_view(document, run)
        self.assertEqual(view["headline"], "DECISION", view)
        facts = " ".join(view["phases"][0]["facts"])
        self.assertIn(str(record["bytes"]) + " bytes, over its 65536-byte bound", facts)
        self.assertEqual([one["label"] for one in run["mail"]["held"]["exits"]], ["setup", "cancel"])
        # A later tick replays the one record.
        tick(job, serving, now=job_fixtures.NOW)
        self.assertEqual(mail_delivery.held_of(job, "job-a"), [record])

    def test_a_conversation_no_worker_could_launch_is_held_before_any_runtime(self):
        """Review r2 EDGE: 96 valid messages make a handoff too large for the worker even to read (a generic fault, no
        DECISION). The host's one pre-check -- the rendered conversation alone over the prompt bound, which the worker
        would refuse whatever else the prompt holds -- holds the launch at preparation as the DECISION with exits."""
        from baton_v12.job_manager import reading
        from baton_v12.job_manager import status as projected_status
        from baton_v12.job_manager import sweep as tick
        from tests.job_manager import fixtures as job_fixtures
        from tests.job_manager.fixtures import admitted_submit as submit_jobs
        from tools import job_observation
        authority = self.authority()
        for number in range(96):
            self.record_mail(authority, self.work, message("many-" + str(number), str(number % 10) * mail.MAX_BODY_BYTES))
        job, control, serving = self.serving()
        submit_jobs(job, self.submission)
        self.template_job(job)
        for _ in range(8):
            tick(job, serving, now=job_fixtures.NOW)
        [record] = mail_delivery.held_of(job, "job-a")
        self.assertIsNone(record["bytes"])
        self.assertIsNone(native_handoffs.delivered_of(control, record["attempt_id"]))  # nothing was launched
        member = mail_delivery.conversation(job, authority, "job-a")
        self.assertGreater(len(conversation.render(member).encode()), 20 * conversation.MAX_PROMPT_BYTES)
        document = projected_status(job, reading._ReadOnly(control), observed_at=job_fixtures.NOW)
        [run] = document["jobs"]
        view = job_observation.job_view(document, run)
        self.assertEqual(view["headline"], "DECISION", view)
        self.assertEqual([one["label"] for one in run["mail"]["held"]["exits"]], ["setup", "cancel"])


class TheExecutedArgvIsWhatIsReported(TestCase):
    """09S (review r4 concern, r1 EDGE): the context receipt and the selected turn's attribution record both name the
    argv the provider process actually runs -- `conversation.carried`, the one transport `_run_provider` launches by
    -- so a prompt one argument cannot carry is reported as it travels: on stdin, no prompt operand (Codex: `-`)."""

    def test_a_132788_byte_context_prompt_is_validated_reported_and_launched_by_its_executed_argv(self):
        """The prompt is composed from parts the host binds (a task under its 64 KiB bound, a correction's bounded
        findings and its attachment listing), the receipt is the adapter's own (`_context_result`, not mocked), and
        the process vector the runner receives is the one it names."""
        import subprocess
        import baton_worker
        import claude_agent
        from baton_v12.contracts import digest_of_bytes
        from baton_v12.worker_manager import provider_context
        feedback = "f" * provider_context.MAX_FEEDBACK_BYTES
        attachments = [{"name": "attachments/" + "a" * 480 + "-" + str(n), "path": "/input/" + provider_context.
                        CORRECTION_ATTACHMENT_FILE.format(n), "bytes": 1, "digest": "sha256:" + "0" * 64}
                       for n in range(100)]
        bare = provider_context.context_prompt({"instructions": "", "verification": ["true"]}, feedback) \
            + provider_context._correction_sections(attachments)
        task = {"instructions": "i" * (132788 - len(bare.encode())), "verification": ["true"]}
        self.assertLessEqual(len(json.dumps(task).encode()), 65536)
        prompt = claude_agent._prompt(task, feedback, attachments)
        self.assertEqual(prompt, provider_context.context_prompt(task, feedback) + provider_context._correction_sections(attachments))
        self.assertEqual(len(prompt.encode()), 132788)
        profile, facts = {"model": "fixture-model"}, {"mode": "restore", "conversation_id": "fixture-session"}
        logical = provider_context.serving_argv(profile, facts, prompt)
        executed = conversation.carried(logical)[0]
        self.assertEqual(executed, logical[:-1])
        contextual = {key: "fixture-" + key for key in ("context_id", "use_id", "attempt_id", "profile_digest",
                                                        "invocation_id", "cli_build", "delivery_digest", "task_digest",
                                                        "invocation_binding_digest")}
        contextual.update(model="fixture-model", mode="restore", conversation_id="fixture-session",
                          prompt_digest=digest_of_bytes(prompt.encode()), argv_digest=baton_worker.digest(executed))
        seen = []

        def run(argv, **options):
            seen.append((argv, options.get("stdin"), options.get("input")))
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        class Reached(Exception):
            pass
        for bound, launches in ((contextual, True), (dict(contextual, argv_digest=baton_worker.digest(logical)), False)):
            agent = claude_agent.ClaudeAgent(run=run)
            agent._seen = {"role": "implementation", "job_execution": {"runtime_input_digest": "sha256:" + "1" * 64,
                                                                     "runtime_policy_digest": "sha256:" + "2" * 64}}
            with self.subTest(executed=launches), \
                    mock.patch.object(claude_agent, "_handoff_context", return_value=None), \
                    mock.patch.object(claude_agent, "_report_operation", return_value=False), \
                    mock.patch.object(agent, "_context_bound", return_value=bound), \
                    mock.patch.object(agent, "_turn_correction", return_value=(feedback, attachments)), \
                    mock.patch.object(agent, "_provider_selection", return_value=None), \
                    mock.patch.object(agent, "_context_intent"), \
                    mock.patch.object(agent, "_resolved_bound", return_value=60), \
                    mock.patch.object(agent, "_bound_activity", side_effect=Reached):
                if launches:
                    with self.assertRaises(Reached):
                        agent._provider(task, claude_agent.OUTPUT_ROOT, None, None)
                    receipt = agent._context_receipt
                    self.assertEqual(receipt["argv_digest"], baton_worker.digest(executed))
                    self.assertEqual(receipt["prompt_digest"], digest_of_bytes(prompt.encode()))
                    agent._run_provider(logical, timeout=5)
                    self.assertEqual(seen, [(executed, None, prompt.encode())])
                    self.assertEqual(baton_worker.digest(seen[0][0]), receipt["argv_digest"])
                else:
                    with self.assertRaisesRegex(claude_agent.TaskRefusal, "actual context prompt or argv disagrees"):
                        agent._provider(task, claude_agent.OUTPUT_ROOT, None, None)
        # A prompt one argument carries keeps its vector (and so every digest bound before 09S).
        short = provider_context.serving_argv(profile, facts, "short")
        self.assertEqual(conversation.carried(short), (short, None))

    def test_the_attribution_record_names_the_executed_argv(self):
        from baton_v12 import provider_policy
        from baton_v12.provider_policy import attribution
        environment = {"PATH": "/usr/bin", "HOME": "/home/w"}
        delivery = {"contract": {"adapter": {"home": "/home/w", "environment_policy": environment}}}
        with mock.patch.object(provider_policy, "context_record", return_value={}):
            for program in ("codex", "claude"):
                for prompt, stdin in (("short", False), ("p" * 132788, True)):
                    with self.subTest(program=program, stdin=stdin):
                        argv = [program, "exec" if program == "codex" else "--print", "--model", "m", prompt]
                        executed = argv[:-1] + (["-"] if program == "codex" else []) if stdin else argv
                        self.assertEqual(conversation.carried(argv)[0], executed)
                        record = attribution.invocation_record(delivery, "implementation", argv, environment, 0)
                        self.assertEqual(record["argv_digest"], provider_policy.digest(executed))
                        self.assertEqual(record["argv_prefix"], argv[:-1])
                        self.assertEqual(record["prompt_bytes"], len(prompt))


class CutoffUnderTheIntakeLock(Posting, traversal.ComposedOneJobCase):
    """09T (review r1 items 10, C-b, C-f; r2 10, C-b): the acceptance samples its mail cutoff -- the Authority
    position -- under the mailbox's one intake lock (`mail.locked`, `mail_delivery.at_verdict`) BEFORE the Control
    transaction opens, holds the lock through the commit, and recovery reuses the recorded position. SIMULATED: the
    mailbox's configuration read is the patched seam (`Posting.with_mailbox`)."""

    REPORT = traversal.TheComposedJobTraversesReviewAndAcceptance.REPORT
    reviewed = traversal.TheComposedJobTraversesReviewAndAcceptance.reviewed

    def setUp(self):
        super().setUp()
        [held] = self.submission["jobs"]
        held["stages"] = [one for one in held["stages"] if one["kind"] != "integration"]

    def opened(self):
        from baton_v12.authority import Authority
        return Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])

    def waiting(self, held):
        return [one["message_id"] for one in mail_delivery.unhandled(held.job, held.control, self.RUN_UUID)]

    def test_the_cutoff_is_sampled_before_the_control_transaction_opens(self):
        """DB-1: no other store is read and no lock is waited on inside Control's write transaction."""
        from baton_v12.worker_manager import review_cycles
        self.with_mailbox()
        held = self.reviewed()
        sampling, seen = mail_delivery.at_verdict, []

        def sampled(*args, **kwargs):
            seen.append(held.control._connection.in_transaction)
            return sampling(*args, **kwargs)
        with mock.patch.object(mail_delivery, "at_verdict", sampled):
            self.drive(held.job, held.composed, "review", "completed")
        self.assertEqual(seen, [False])
        [recorded] = review_cycles.verdict_cutoffs_for_attempt(held.control, held.review)
        self.assertTrue(recorded["mailbox"])

    def test_with_no_mail_set_up_no_lock_is_taken_and_no_mail_holds_the_run(self):
        from baton_v12.worker_manager import review_cycles
        held = self.reviewed()
        authority = self.opened()
        self.addCleanup(authority.dispose)
        self.record_mail(authority, self.work, message("unset-1", "Recorded with no mailbox set up."))
        with mock.patch.object(mail, "locked", side_effect=AssertionError("no lock without a mailbox")), \
                mock.patch.object(mail_delivery, "mailbox", return_value=None):
            self.drive(held.job, held.composed, "review", "completed")
        [recorded] = review_cycles.verdict_cutoffs_for_attempt(held.control, held.review)
        self.assertFalse(recorded["mailbox"])
        self.assertEqual(self.waiting(held), [])

    def test_mail_set_up_but_unusable_refuses_with_the_repair_never_reads_as_absent(self):
        with mock.patch.object(mail_delivery, "_destination", return_value="/instance"), \
                mock.patch.object(mail_delivery, "selector", return_value="/instance/instance.json"), \
                mock.patch.object(mail, "configured", side_effect=mail.MailRefusal("mail.json cannot be read")):
            with self.assertRaises(ContractRefusal) as refused:
                mail_delivery.mailbox(mock.Mock())
        self.assertIn("cannot be used now", str(refused.exception))
        self.assertEqual([one["label"] for one in refused.exception.exits], ["setup"])

    def test_a_crash_between_the_commit_and_the_release_keeps_the_recorded_cutoff(self):
        from baton_v12.worker_manager import review_cycles
        self.with_mailbox()
        held = self.reviewed()
        authority = self.opened()
        self.addCleanup(authority.dispose)
        before = message("crash-before", "Recorded before the acceptance.")
        self.record_mail(authority, self.work, before)
        down = message("crash-down", "Recorded while the manager is down, after the acceptance committed.")
        recording, crashed = review_cycles.record_verdict, []

        class Crash(Exception):
            pass

        def recorded(*args, **kwargs):
            answer = recording(*args, **kwargs)
            if not crashed:
                crashed.append(answer)
                raise Crash("the manager died after the acceptance committed, before the lock was released")
            return answer
        with mock.patch.object(review_cycles, "record_verdict", recorded):
            try:
                self.drive(held.job, held.composed, "review", "completed")
            except Crash:
                pass
        self.assertEqual(len(crashed), 1, "the acceptance committed before the simulated crash")
        # The lock is free again (a dead process's descriptor closes with it; here the ending's `finally`).
        os.close(mail.locked(self.box, wait=False))
        self.record_mail(authority, self.work, down)
        [cutoff] = review_cycles.verdict_cutoffs_for_attempt(held.control, held.review)
        # RECOVERY: ordinary ticks re-enter the ending; the verdict replays and nothing samples again.
        with mock.patch.object(mail_delivery, "at_verdict", side_effect=AssertionError("recovery never samples")):
            self.drive(held.job, held.composed, "review", "completed")
        self.assertEqual(review_cycles.verdict_cutoffs_for_attempt(held.control, held.review), [cutoff])
        self.assertEqual(mail_delivery.cutoff(held.job, held.control, self.RUN_UUID), cutoff)
        worker_inbox.read(held.job, authority, self.RUN_UUID)
        self.assertEqual(self.waiting(held), [before["message_id"]])


class RacingIntakeReachesTheSuccessorRun(Posting, TestCase):
    """09T (review r2 C-f), over the installed, serving instance `EveryOfferedExitRuns` drives: a `mail receive`
    racing the acceptance -- started between the cutoff's sample and the verdict's commit -- waits for the intake
    lock, lands after the commit, never holds the accepted Run, and is delivered to the ACTUAL successor Run's first
    attempt. SIMULATED: the racing intake is a thread taking the real lock and recording as `mail receive` does."""

    installed, post, status, run_exit = (EveryOfferedExitRuns.installed, EveryOfferedExitRuns.post,
                                         EveryOfferedExitRuns.status, EveryOfferedExitRuns.run_exit)

    def test_mail_received_between_the_sample_and_the_commit_holds_only_the_successor_run(self):
        import threading
        from baton_v12.worker_manager import review_cycles
        case, held = self.installed()
        old = case.driven(held, case.job)
        self.assertEqual(case.turn(held, "implementation", old["attempt_id"], case.job), 0)
        review = case.driven(held, case.job, kind="review")
        reviewer = case.worker_of(held["composed"], "review")
        attachment = review_cycles.review_for_attempt(held["control"], attempt_id=review["attempt_id"],
                                                      generation=reviewer.stage.deployment.generation_of(review["attempt_id"]))
        checkpoint = review_cycles.checkpoint_of(held["control"], attachment["checkpoint_id"])
        case._judging = case.reviewing_agent(checkpoint["evidence"], verdict="accepted")
        before = message("race-before", "Recorded before the acceptance.")
        self.post(before)
        self.assertEqual(case.turn(held, "review", review["attempt_id"], case.job), 0)
        case._judging = None
        racing = message("race-intake", "Received while the acceptance holds the intake lock.")
        events, failures = dict(started=threading.Event(), recorded=threading.Event()), []

        def intake():
            events["started"].set()
            lock = mail.locked(self.box)
            try:
                self.post(racing)
                events["recorded"].set()
            except BaseException as failure:
                failures.append(failure)
            finally:
                os.close(lock)
        thread, sampling = threading.Thread(target=intake), mail_delivery.at_verdict

        def sampled(*args, **kwargs):
            # THE HOOK BETWEEN THE SAMPLE AND THE COMMIT: sampled with the lock held, then intake starts.
            answer = sampling(*args, **kwargs)
            thread.start()
            events["started"].wait(5)
            self.assertFalse(events["recorded"].wait(0.3), "intake recorded mail while the acceptance held the lock")
            return answer
        with mock.patch.object(mail_delivery, "at_verdict", sampled):
            case.driven(held, case.job, kind="review", want="completed")
        thread.join(10)
        self.assertEqual(failures, [])
        self.assertTrue(events["recorded"].is_set(), "intake ran once the acceptance released the lock")
        run, _ = self.status(case.job)
        self.assertEqual([one["message_id"] for one in run["mail"]["unhandled"]], [before["message_id"]])
        # THE SUCCESSOR RUN: replace the held Run; its first attempt is delivered both messages, the racing one too.
        replace = next(one for one in run["mail"]["exits"] if one["label"] == "replace")
        successor = json.loads(self.run_exit(replace))["run_id"]
        new = case.driven(held, successor)
        delivered = native_handoffs.delivered_of(held["control"], new["attempt_id"])
        self.assertEqual(conversation.message_ids(delivered["conversation"]), [before["message_id"], racing["message_id"]])
