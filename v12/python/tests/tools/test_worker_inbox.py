"""Job inbox acceptance over real Job, Authority and custody owners.

Provider and engine seams are deterministic; no live services are required.
The retained interleaving preserves main display order and tests the distinct
inbox publication cursor mandated by the owner.
"""
import os
from unittest import TestCase, mock

from baton_v12.job_manager import main_thread, worker_inbox, JobStore
from tests.job_manager import test_native_handoffs as fixture


class MainThreadCursorPrerequisite(fixture.HandoffCase):
    def test_inflight_note_is_published_after_the_fetched_request(self):
        actor = dict(authority_uuid=self.AUTHORITY, participant=fixture.OWNER,
                     principal=self.authority.principal_of(fixture.OWNER), uid=os.getuid())
        write = main_thread._write
        delivered = []

        def interleaved(store, kind, operation, operands, count):
            # note() has already captured its Authority-message count. Before
            # its Job-journal commit, a request commits and a reader fetches it.
            self.yielded()
            delivered.extend(worker_inbox.read(self.jobs, self.authority, 'job-a')['entries'])
            return write(store, kind, operation, operands, count)

        with mock.patch.object(main_thread, '_write', interleaved):
            note = main_thread.note(self.jobs, self.authority, 'job-a', 'owner note',
                                    actor=actor, operation_id='inflight-note')
        current = main_thread.read(self.jobs, self.authority, 'job-a')['entries']
        self.assertEqual(len(delivered), 1)
        self.assertEqual(len(current), 2)
        self.assertIn(note, current)
        # Main still displays the note before the request: this assertion
        # explicitly preserves the old display order instead of demanding a
        # stable display prefix (the superseded c1898051 expectation).
        self.assertEqual(current[0]['message_id'], note['message_id'])
        after = delivered[-1]['sequence']
        page = worker_inbox.read(self.jobs, self.authority, 'job-a', after=after)
        self.assertEqual([entry['message_id'] for entry in page['entries']], [note['message_id']])
        self.assertGreater(page['last_sequence'], after)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a', after=page['last_sequence'])['entries'], [])
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a')['entries'], delivered + page['entries'])
        self.jobs.close()
        self.jobs = JobStore.open(os.path.join(self.root, 'handoff-jobs.sqlite3'), authority_uuid=self.AUTHORITY, incarnation='restarted', clock=self.clock)
        self.addCleanup(self.jobs.close)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a', after=after), page)
        self.assertEqual(main_thread.note(self.jobs, self.authority, 'job-a', 'owner note', actor=actor, operation_id='inflight-note'), note)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a', after=after), page)


class InboxAcceptance(fixture.HandoffCase):
    def actor(self):
        return dict(authority_uuid=self.AUTHORITY, participant=fixture.OWNER,
                    principal=self.authority.principal_of(fixture.OWNER), uid=os.getuid())

    def note(self, name, job='job-a'):
        return main_thread.note(self.jobs, self.authority, job, name, actor=self.actor(), operation_id=name)

    def test_library_bounds_isolation_replay_and_delivery_evidence(self):
        import importlib.util
        import json
        from pathlib import Path
        from baton_v12.contracts import ContractRefusal
        from tests.job_manager.fixtures import admitted_submit as submit
        from tests.job_manager.fixtures import job, stage, submission
        from baton_v12.worker_manager import exchange
        # Both Jobs use the same real Authority and Job owners, with services stopped.
        submit(self.jobs, submission('inbox-second', [job('job-b', [stage()])]))
        self.note('foreign-note', 'job-b')
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a')['entries'], [])
        one = self.note('first')
        first = worker_inbox.read(self.jobs, self.authority, 'job-a')
        self.assertEqual(len(first['entries']), 1)
        self.assertEqual(first['entries'][0]['author'], fixture.OWNER)
        self.assertEqual(first['entries'][0]['kind'], main_thread.NOTE)
        self.assertEqual(first['entries'][0]['message_id'], one['message_id'])
        worker_inbox.read(self.jobs, self.authority, 'job-b')
        self.note('second')
        second = worker_inbox.read(self.jobs, self.authority, 'job-a', after=first['last_sequence'])
        self.assertGreater(second['last_sequence'], first['last_sequence'] + 1)
        self.assertEqual([entry['body'] for entry in second['entries']], ['second'])
        for after in (-1, True, '0', None, 2**63, second['last_sequence']+1):
            with self.subTest(after=after), self.assertRaises(ContractRefusal):
                worker_inbox.read(self.jobs, self.authority, 'job-a', after=after)
        with self.assertRaises(ContractRefusal):
            worker_inbox.read(self.jobs, self.authority, 'absent')
        with self.assertRaises(ContractRefusal):
            worker_inbox.read(self.jobs, mock.Mock(authority_uuid='foreign'), 'job-a')
        for limit in (0, True, 129, '1'):
            with self.assertRaises(ContractRefusal):
                worker_inbox.read(self.jobs, self.authority, 'job-a', limit=limit)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a', limit=1), first)
        start = worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'attempt-inbox')
        with self.assertRaises(ContractRefusal):
            worker_inbox.phase_start(self.jobs, self.authority, 'job-b', 'attempt-inbox')
        self.note('later')
        self.assertEqual(worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'attempt-inbox'), start)
        self.assertEqual(worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'next-attempt')['entries'][-1]['body'], 'later')
        delivery = exchange.materialize(os.path.join(self.root, 'inbox-exchange'), attempt_id='attempt-inbox', workspace_group=self.group)
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        foreign_delivery = exchange.materialize(os.path.join(self.root, 'other-inbox'), attempt_id='other-attempt', workspace_group=self.group)
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-b', foreign_delivery)
        self.assertEqual([entry['body'] for entry in worker_inbox.phase_start(self.jobs, self.authority, 'job-b', 'other-attempt')['entries']], ['foreign-note'])
        path = Path(__file__).resolve().parents[3] / 'worker' / 'worker_inbox.py'
        spec = importlib.util.spec_from_file_location('confined_inbox', path)
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        foreign = worker.fetch(0, command_root=foreign_delivery.command_root, event_root=foreign_delivery.event_root)
        self.assertEqual([entry['body'] for entry in foreign['entries']], ['foreign-note'])
        fetched = worker.fetch(first['last_sequence'], command_root=delivery.command_root, event_root=delivery.event_root)
        self.assertEqual([entry['body'] for entry in fetched['entries']], ['second', 'later'])
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        self.assertEqual(worker_inbox.fetched_of(self.jobs, 'job-a', delivery.attempt_id), fetched['last_sequence'])
        import worker_inbox as confined
        import scripted_agent
        import codex_agent
        import claude_agent
        self.assertIs(codex_agent.CodexAgent._provider, claude_agent.ClaudeAgent._provider)
        with mock.patch.multiple(confined, COMMAND_ROOT=delivery.command_root, EVENT_ROOT=delivery.event_root):
            agent = scripted_agent.ScriptedAgent()
            self.assertEqual(agent.work({}, [])['disposition'], 'completed')
            self.assertIn(confined.INSTRUCTIONS, agent.inbox_instructions)
            self.assertEqual([entry['body'] for page in agent.inbox_pages for entry in page['entries']], ['first', 'second', 'later'])
        evidence = Path(delivery.event_root) / 'inbox-fetched.json'
        for invalid in ({'attempt_id': 'foreign', 'last_sequence': 0},
                        {'attempt_id': delivery.attempt_id, 'last_sequence': 2**63},
                        {'attempt_id': delivery.attempt_id, 'last_sequence': True},
                        {'attempt_id': delivery.attempt_id, 'last_sequence': fetched['last_sequence']+1},
                        {'attempt_id': delivery.attempt_id, 'last_sequence': 0, 'extra': 1}):
            evidence.write_text(json.dumps(invalid))
            # W386413 R1: validation is unchanged and strict at its own
            # boundary, but the manager's tick contains the refusal to this
            # attempt: it is journalled there and the cursor is unchanged.
            with self.assertRaises(ContractRefusal) as caught:
                observed = exchange.observed_inbox(delivery)
                worker_inbox.record_fetched(self.jobs, 'job-a', delivery.attempt_id, observed)
            worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
            self.assertEqual(worker_inbox.refused_of(self.jobs, 'job-a', delivery.attempt_id), str(caught.exception))
            self.assertEqual(worker_inbox.fetched_of(self.jobs, 'job-a', delivery.attempt_id), fetched['last_sequence'])
        evidence.write_text(' ' * 65537)
        with self.assertRaises(ContractRefusal):
            exchange.observed_inbox(delivery)
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        self.assertIn('wider than 65536 bytes', worker_inbox.refused_of(self.jobs, 'job-a', delivery.attempt_id))
        self.assertEqual(worker_inbox.fetched_of(self.jobs, 'job-a', delivery.attempt_id), fetched['last_sequence'])
        self.assertIsNone(worker_inbox.refused_of(self.jobs, 'job-b', foreign_delivery.attempt_id))
        evidence.write_text(json.dumps(dict(attempt_id=delivery.attempt_id, last_sequence=first['last_sequence'])))
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        self.assertEqual(worker_inbox.fetched_of(self.jobs, 'job-a', delivery.attempt_id), fetched['last_sequence'])
        for document in Path(delivery.command_root).glob('.inbox*.json'):
            text = document.read_text()
            for forbidden in ('job-b', 'foreign-note', self.AUTHORITY, 'authority_uuid', 'checkpoint_ref', 'actor'):
                self.assertNotIn(forbidden, text)



    def test_pages_are_bounded_and_the_retained_module_has_one_registration(self):
        import json
        from pathlib import Path
        for number in range(5):
            main_thread.note(self.jobs, self.authority, 'job-a', str(number) + 'x' * 16380,
                             actor=self.actor(), operation_id='bounded-' + str(number))
        first = worker_inbox.read(self.jobs, self.authority, 'job-a')
        self.assertLessEqual(len(json.dumps(first).encode()), worker_inbox.MAX_BYTES)
        self.assertEqual(len(first['entries']), 3)
        second = worker_inbox.read(self.jobs, self.authority, 'job-a', after=first['last_sequence'])
        self.assertEqual(len(second['entries']), 2)
        self.assertGreater(second['entries'][0]['sequence'], first['last_sequence'])
        registry = Path(__file__).resolve().parents[2] / 'tools' / 'parallel_test.py'
        self.assertEqual(registry.read_text().count('"tests.tools.test_worker_inbox"'), 1)

    def test_phase_start_journal_is_frozen_for_both_roles_and_empty_bytes_unchanged(self):
        import json
        from types import SimpleNamespace
        from baton_v12.job_manager import native_handoffs
        from tools.stage_execution import StageComposition
        deployment = SimpleNamespace(jobs=self.jobs, control=self.control, authority=self.authority)
        stage = dict(job_id='job-a', stage_id='job-a/implementation', episode=1, attempt_id='empty-start')
        implementation = StageComposition(deployment, role='implementation', worker_id='impl')
        empty = implementation.handoff_document_for(stage, outputs=[])
        expected = native_handoffs.delivered_context(self.jobs, self.control, self.authority, role='implementation', job_id='job-a', stage_id=stage['stage_id'], episode=1)
        self.assertEqual(empty, native_handoffs.context_bytes(expected))
        self.note('before-start')
        for role in ('implementation', 'review'):
            composition = StageComposition(deployment, role=role, worker_id=role)
            stage.update(stage_id='job-a/'+role, attempt_id=role+'-start')
            raw = composition.handoff_document_for(stage, outputs=[])
            page = worker_inbox.phase_start(self.jobs, self.authority, 'job-a', stage['attempt_id'])
            self.assertEqual(page['entries'][0]['body'], 'before-start')
            self.assertGreater(page['last_sequence'], 0)
            record = json.loads(self.jobs.operation_record('worker-inbox.start:' + stage['attempt_id'])['result'])
            self.assertEqual(record['page'], page)
            self.assertEqual(record['attempt_id'], stage['attempt_id'])
            self.assertEqual(native_handoffs.context_bytes(native_handoffs.delivered_of(self.control, stage['attempt_id'])), raw)
            self.assertEqual(composition.handoff_document_for(stage, outputs=[]), raw)


from tests.tools import test_native_handoffs as composed_fixture


class SameTurnInbox(composed_fixture.HandoffJobCase):
    def test_manager_thread_note_and_ruling_reach_a_running_provider(self):
        import io
        import json
        from pathlib import Path
        from tools import instance, job_manager
        from baton_v12.job_manager import episodes
        import worker_inbox as confined
        # Install the selector over the actual stores served by this fixture,
        # before opening the Job. The CLI gets no substituted store or actor.
        places = instance.layout(self.root)
        Path(places['stores']).mkdir(mode=0o700)
        os.rename(self.authority_path, places['authority_store'])
        self.authority_path = self.config['authority_store'] = places['authority_store']
        self.job_path, self.control_path = places['job_store'], places['control_store']
        Path(places['distro']).mkdir()
        Path(places['command']).write_text('deterministic fixture runtime')
        selector = instance.emit(self.root, authority_uuid=self.config['authority_uuid'], identity={'fixture': True},
                                 runtime=instance.manifest(places['distro']), now=1)
        instance.publish(places['instance'], selector)
        instance.publish(places['install_inputs'], {'owner_participant': composed_fixture.OWNER})
        held = self.started()
        live = episodes.live_of(held.job, 'job-a/implementation')
        original = self.provider
        posted = []
        def provider(*args, **kwargs):
            invoke = original(*args, **kwargs)
            def run(argv, **options):
                if argv[0] == 'claude' and '--version' not in argv and not posted:
                    for action in ('note', 'ruling'):
                        output = io.StringIO()
                        self.assertEqual(job_manager.main(['thread', action, '--instance', places['instance'], '--job', 'job-a',
                            '--request-id', 'live-' + action, '--body', 'posted while running: ' + action],
                            clock=lambda: composed_fixture.fixtures.NOW, stream=output), 0)
                        posted.append(action)
                    # Normal serving tick publishes into the still-running
                    # attempt; notes/rulings do not interrupt or replace it.
                    held.composed._inbox_tick()
                    self.assertEqual(episodes.live_of(held.job, 'job-a/implementation'), live)
                    delivery = self.worker_of(held.composed, 'implementation')._adopted(dict(live, job_id='job-a', kind='implementation')).exchange
                    page = confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)
                    self.assertEqual([entry['kind'] for entry in page['entries']], ['main.note', 'main.ruling'])
                    self.assertEqual(confined.fetch(page['last_sequence'], command_root=delivery.command_root, event_root=delivery.event_root)['entries'], [])
                    self.assertEqual(confined.rulings(command_root=delivery.command_root)['entries'][0]['status'], 'active')
                return invoke(argv, **options)
            return run
        with mock.patch.object(self, 'provider', provider):
            self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                      edits={'harness.py': "print('live delivery observed')\n"}), 0)
        self.assertEqual(posted, ['note', 'ruling'])

    def test_standing_replacement_preserves_hold_and_is_visible_to_later_roles(self):
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import episodes, native_handoffs, sweep
        import worker_inbox as worker

        held = self.answered(self.yielded(), response=composed_fixture.ESCALATION)
        self.drive(held.job, held.composed, 'review', native_handoffs.ANSWERED_STATE)
        authority = self.authority()
        actor = dict(authority_uuid=authority.authority_uuid, participant=composed_fixture.OWNER,
                     principal=authority.principal_of(composed_fixture.OWNER), uid=os.getuid())
        stage = 'job-a/implementation'
        def publish(key, text, *replaces):
            return main_thread.ruling(held.job, authority, 'job-a', text, operation_id=key, supersedes=replaces, actor=actor)
        def requests():
            return main_thread.read(held.job, authority, 'job-a')['open_requests']

        pending = requests()
        self.assertEqual(len(pending), 1)
        r1 = publish('r1', 'Permit the instruction mirror.')
        r2 = publish('r2', 'Use python3.')
        prior = main_thread.read(held.job, authority, 'job-a')['rulings']
        self.assertEqual([one['status'] for one in prior], ['active', 'active'])
        r3 = publish('r3', 'Keep both instruction copies identical.', r1['message_id'])
        self.assertEqual(publish('r3', r3['body'], r1['message_id']), r3)
        held.composed.close()
        self.reconnected(held)
        for _ in range(3):
            sweep(held.job, held.composed, now=composed_fixture.fixtures.NOW)
        self.assertEqual(requests(), pending)
        self.assertEqual(episodes.live_of(held.job, stage)['episode'], 1)
        self.assertEqual(self.operations(held.job, native_handoffs.CONTINUE_KIND), 0)
        def answer(checkpoint):
            return main_thread.answer(held.job, authority, 'job-a', pending[0]['request_id'], 'Proceed.',
                                     phase=stage, checkpoint_id=checkpoint, actor=actor)
        with self.assertRaises(ContractRefusal):
            answer('other-checkpoint')
        self.assertEqual(requests(), pending)
        decision = answer(pending[0]['checkpoint_id'])
        self.assertEqual(answer(pending[0]['checkpoint_id']), decision)
        self.resumed(held)

        def inspect(role):
            live = episodes.live_of(held.job, 'job-a/' + role)
            held.composed._inbox_tick()
            adopted = self.worker_of(held.composed, role)._adopted(dict(live, job_id='job-a', kind=role))
            command = adopted.exchange.command_root
            actual = worker.rulings(command_root=command)['entries']
            self.assertEqual([(r['message_id'], r['body']['text'], r['status']) for r in actual],
                             [(r1['message_id'], r1['body'], 'superseded'), (r2['message_id'], r2['body'], 'active'),
                              (r3['message_id'], r3['body'], 'active')])
            self.assertEqual(actual[-1]['body']['supersedes'], [r1['message_id']])
            with mock.patch.object(worker, 'MAX_ENTRIES', 1):
                first = worker.rulings(command_root=command)
                self.assertEqual(first['entries'], actual[:1])
                self.assertEqual(worker.rulings(first['last_sequence'], command_root=command)['entries'], actual[1:2])
        inspect('implementation')
        self.assertEqual(self.turn(held.control, 'implementation', held.resumed, held.resumed_roots,
                                   edits={'harness.py': "print('finished')\n"}), 0)
        self.drive(held.job, held.composed, 'review', 'waiting', ticks=16)
        inspect('review')
        self.assertEqual(self.operations(held.job, native_handoffs.CONTINUE_KIND), 1)

    def test_note_fetched_before_candidate_in_same_attempt_and_after_restart(self):
        import worker_inbox as confined
        import claude_agent
        from baton_v12.job_manager import episodes, native_handoffs
        held = self.started()
        live = episodes.live_of(held.job, 'job-a/implementation')
        order = []
        provider = self.provider
        errors = []

        def scripted(*args, **kwargs):
            run = provider(*args, **kwargs)
            def invoke(argv, **options):
                try:
                    if argv[0] == claude_agent.PROVIDER_PROGRAM:
                        order.append('provider-started')
                        self.assertIn(confined.INSTRUCTIONS, argv[-1])
                        authority = self.authority()
                        actor = dict(authority_uuid=authority.authority_uuid, participant=composed_fixture.OWNER,
                                     principal=authority.principal_of(composed_fixture.OWNER), uid=os.getuid())
                        before = self.states(held.job, held.composed)
                        note = main_thread.note(held.job, authority, 'job-a', 'during this turn', actor=actor, operation_id='same-turn')
                        held.composed._inbox_tick()
                        self.assertEqual(self.states(held.job, held.composed), before)
                        launched = self.worker_of(held.composed, 'implementation')._adopted(dict(live, job_id='job-a', kind='implementation'))
                        page = confined.fetch(0, command_root=launched.exchange.command_root, event_root=launched.exchange.event_root)
                        self.assertEqual([entry['message_id'] for entry in page['entries']], [note['message_id']])
                        self.assertEqual(episodes.live_of(held.job, 'job-a/implementation'), live)
                        order.append('fetched')
                        held.composed._inbox_tick()
                        self.reconnected(held)
                        main_thread.note(held.job, authority, 'job-a', 'after restart', actor=actor, operation_id='after-restart')
                        held.composed._inbox_tick()
                        self.assertEqual(worker_inbox.fetched_of(held.job, 'job-a', held.attempt_id), page['last_sequence'])
                        newer = confined.fetch(page['last_sequence'], command_root=launched.exchange.command_root, event_root=launched.exchange.event_root)
                        self.assertEqual([entry['body'] for entry in newer['entries']], ['after restart'])
                        held.composed._inbox_tick()
                        self.assertEqual(confined.fetch(newer['last_sequence'], command_root=launched.exchange.command_root, event_root=launched.exchange.event_root)['entries'], [])
                        self.assertEqual(episodes.live_of(held.job, 'job-a/implementation'), live)
                        self.assertEqual(self.states(held.job, held.composed), before)
                        from baton_v12.job_manager import projection
                        from tools import job_observation, job_tui
                        import json
                        snapshot = projection.status(held.job, held.composed, observed_at=composed_fixture.fixtures.NOW)
                        snapshot = json.loads(json.dumps(snapshot))
                        job = next(one for one in snapshot['jobs'] if one['job_id'] == 'job-a')
                        stage = next(one for one in job['stages'] if one['kind'] == 'implementation')
                        self.assertEqual(stage['inbox_delivery']['attempts'][held.attempt_id], newer['last_sequence'])
                        view = job_observation.stage_view(stage, snapshot['observed_at'], job)
                        text = '\n'.join(job_observation.attempt_lines(view, detail=True))
                        self.assertIn('delivery only; comprehension and action unknown', text)
                        text = '\n'.join(job_tui._phase_block(view, True, 1000))
                        self.assertIn('delivery only; comprehension and action unknown', text)
                except Exception as failure:
                    import traceback
                    errors.append(traceback.format_exc())
                    raise
                return run(argv, **options)
            return invoke
        with mock.patch.object(self, 'provider', scripted):
            self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                      edits={'harness.py': "print('candidate after fetch')\n"}), 0, errors)
        order.append('candidate-handed-off')
        self.assertEqual(order, ['provider-started', 'fetched', 'candidate-handed-off'])
        authority = self.authority()
        actor = dict(authority_uuid=authority.authority_uuid, participant=composed_fixture.OWNER,
                     principal=authority.principal_of(composed_fixture.OWNER), uid=os.getuid())
        main_thread.note(held.job, authority, 'job-a', 'after ending', actor=actor, operation_id='after-ending')
        self.drive(held.job, held.composed, 'review', 'waiting')
        reviewer = self.only_attempt(held.composed, 'review')
        context = worker_inbox.phase_start(held.job, authority, 'job-a', reviewer)
        self.assertEqual([entry['body'] for entry in context['entries']], ['during this turn', 'after restart', 'after ending'])
        self.assertGreater(context['last_sequence'], 0)
        import copy
        import json
        report = copy.deepcopy(composed_fixture.composed.TheComposedJobTraversesReviewAndAcceptance.REPORT)
        self.assertEqual(self.turn(held.control, 'review', reviewer,
                                   self.mounted(held.composed, 'review', reviewer),
                                   edits={'review-report.json': json.dumps(report)}), 0)
        self.assertIn(confined.INSTRUCTIONS, self.prompts[-1])
        self.assertIn('after ending', self.prompts[-1])


class InboxPromptCompatibility(TestCase):
    def test_bound_prompt_and_argv_keep_exact_bytes_with_inbox_available(self):
        import baton_worker
        import claude_agent
        import worker_inbox as confined
        prompt = "Exact bound prompt with unicode: \u03bb\n"
        contextual = dict(model='fixture-model', mode='open', conversation_id='fixture-session')
        argv = [claude_agent.PROVIDER_PROGRAM, *claude_agent.PROVIDER_ARGUMENTS,
                '--model', contextual['model'], '--session-id', contextual['conversation_id'], prompt]
        contextual.update(prompt_digest=claude_agent._task_digest(prompt.encode()), argv_digest=baton_worker.digest(argv))
        agent = claude_agent.ClaudeAgent()
        class ReachedValidatedInvocation(Exception):
            pass
        with mock.patch.object(agent, '_context_bound', return_value=contextual), \
             mock.patch.object(agent, '_provider_selection', return_value=None), \
             mock.patch.object(agent, '_context_intent') as intent, \
             mock.patch.object(agent, '_context_result'), \
             mock.patch.object(agent, '_bound_activity', side_effect=ReachedValidatedInvocation), \
             mock.patch.object(confined, 'available', return_value=True), \
             mock.patch.object(confined, 'prompt') as addendum, \
             mock.patch.object(agent, 'provider_argv', wraps=agent.provider_argv) as rendered:
            with self.assertRaises(ReachedValidatedInvocation):
                agent._provider({}, claude_agent.OUTPUT_ROOT, None, None, prompt=prompt)
            rendered.assert_called_once_with(prompt)
            intent.assert_called_once_with(contextual)
            addendum.assert_not_called()
            # Keep the original integrity guard effective for changed bytes.
            with self.assertRaisesRegex(claude_agent.TaskRefusal, 'actual context prompt or argv disagrees'):
                agent._provider({}, claude_agent.OUTPUT_ROOT, None, None, prompt=prompt + 'changed')
            self.assertEqual(intent.call_count, 1)
        from baton_v12 import provider_policy
        from pathlib import Path
        canonical = Path(__file__).resolve().parents[4] / 'docs' / 'V12-WORKER-INSTRUCTIONS.md'
        self.assertEqual(provider_policy.worker_instructions(), canonical.read_bytes())
        self.assertIn(b'worker_inbox.py --after SEQUENCE', canonical.read_bytes())
        for instructions in (canonical.read_text(), confined.INSTRUCTIONS):
            self.assertIn('worker_inbox.py --rulings', instructions)
            self.assertIn('If active rulings conflict without an explicit replacement, ask the owner', instructions)

    def test_unbound_prompt_addendum_requires_available_inbox(self):
        import claude_agent
        import worker_inbox as confined
        agent = claude_agent.ClaudeAgent()
        class ReachedInvocation(Exception):
            pass
        for available in (True, False):
            with self.subTest(available=available), \
                 mock.patch.object(agent, '_context_bound', return_value=None), \
                 mock.patch.object(agent, '_provider_selection', return_value=None), \
                 mock.patch.object(agent, '_bound_activity', side_effect=ReachedInvocation), \
                 mock.patch.object(confined, 'available', return_value=available), \
                 mock.patch.object(confined, 'prompt', return_value=' inbox addendum') as addendum, \
                 mock.patch.object(agent, 'provider_argv', wraps=agent.provider_argv) as rendered:
                with self.assertRaises(ReachedInvocation):
                    agent._provider({}, None, None, None, prompt='original')
                rendered.assert_called_once_with('original inbox addendum' if available else 'original')
                self.assertEqual(addendum.call_count, int(available))



from tests.tools import test_stage_execution as traversal


class ContainedAcknowledgement(traversal.TwoBoundJobsTraverseServingAndCorrection):
    """W386413 R1: a refused acknowledgement stays on its own attempt.

    Two bound Jobs code at once on their own producers. Job A's live attempt
    carries a worker-written inbox-fetched.json the manager refuses; ordinary
    sweeps and a manager restart keep serving. Job B receives its own inbox
    publication, records its own valid acknowledgement, completes its
    implementation after the restart and reaches review. A's refusal stays
    visible on A's attempt, A's cursor is unchanged, and a later valid
    acknowledgement from A is still recorded. Inherited traversal cases are
    not collected here; they run in their own module only.
    """

    def exchange_of(self, held, job_id, attempt_id, kind="implementation"):
        from baton_v12.job_manager import episodes
        worker_id, _prepared = self.preparing(held.composed, attempt_id)
        worker = {one["worker_id"]: one for one in held.composed.workers}[worker_id]["operations"]._worker
        live = episodes.live_of(held.job, job_id + "/" + kind)
        self.assertEqual(live["attempt_id"], attempt_id)
        return worker._adopted(dict(live, job_id=job_id, kind=kind)).exchange

    def sweeps(self, held, count=3):
        from baton_v12.job_manager import sweep
        for _ in range(count):
            sweep(held.job, held.composed, now=traversal.NOW)

    def restarted(self, held):
        from tools import stage_execution
        composed = stage_execution.operations_from(
            self.composed_document(line_declared_base=self.base, **self.traversing()),
            held.job, held.control, engine_run=self.engine,
            credential_provider=lambda provider, reference: self.secret,
            clock=lambda: traversal.NOW, checkout=self.checkout)
        self.addCleanup(composed.close)
        held.composed = composed
        return held

    def test_refused_acknowledgement_is_contained_across_sweeps_and_restart(self):
        import json
        import worker_inbox as confined
        from baton_v12.authority import Authority
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import manager, projection
        from tools import job_observation, job_tui
        held = self.coding()
        a_exchange = self.exchange_of(held, "job-a", held.first)
        b_exchange = self.exchange_of(held, "job-b", held.second)
        # Job A's worker writes an acknowledgement outside the helper's contract.
        claimed = {"attempt_id": held.first, "last_sequence": 2**40}
        with open(os.path.join(a_exchange.event_root, "inbox-fetched.json"), "w") as handle:
            json.dump(claimed, handle)
        authority = Authority.open(self.authority_path, expected_authority_uuid=self.config["authority_uuid"])
        self.addCleanup(authority.dispose)
        participant = self.config["participant"]
        actor = dict(authority_uuid=authority.authority_uuid, participant=participant,
                     principal=authority.principal_of(participant), uid=os.getuid())
        note = main_thread.note(held.job, authority, "job-b", "for job b", actor=actor, operation_id="job-b-note")
        self.sweeps(held)
        reason = worker_inbox.refused_of(held.job, "job-a", held.first)
        self.assertIn("not published to this attempt", reason)
        self.assertIsNone(worker_inbox.fetched_of(held.job, "job-a", held.first))
        # Validation itself is unchanged and strict at the library boundary.
        with self.assertRaises(ContractRefusal):
            worker_inbox.record_fetched(held.job, "job-a", held.first, claimed)
        # Job B was served on the same sweeps: its publication reached its own
        # exchange, and its own valid acknowledgement is recorded.
        page = confined.fetch(0, command_root=b_exchange.command_root, event_root=b_exchange.event_root)
        self.assertEqual([one["message_id"] for one in page["entries"]], [note["message_id"]])
        self.sweeps(held, count=1)
        self.assertEqual(worker_inbox.fetched_of(held.job, "job-b", held.second), page["last_sequence"])
        self.assertIsNone(worker_inbox.refused_of(held.job, "job-b", held.second))
        # Job B's implementation completes on ordinary sweeps while A's
        # refusal is evaluated on every one of them.
        self.produced(held, "job-b", held.second, self.B_FEATURE,
                      edits={"feature.py": self.B_FEATURE, "feature_check.py": self.B_CHECK})
        # A manager restart over the same stores: reconcile and sweeps serve on,
        # and Job B's review is reached and delivered B's own inbox at phase start.
        self.restarted(held)
        manager.reconcile(held.job, held.composed, now=traversal.NOW)
        self.drive_job(held.job, held.composed, "job-b", "review", "waiting")
        reviewer = self.one_attempt_of(held.composed, "review-worker-b")
        start = worker_inbox.phase_start(held.job, authority, "job-b", reviewer)
        self.assertEqual([one["message_id"] for one in start["entries"]], [note["message_id"]])
        # A's refusal is still visible on A's attempt, its cursor unchanged,
        # and A's own stage was not ended or held by it.
        self.assertEqual(self.states_for(held.job, held.composed, "job-a")["implementation"], "waiting")
        self.assertIsNone(worker_inbox.fetched_of(held.job, "job-a", held.first))
        snapshot = json.loads(json.dumps(projection.status(held.job, held.composed, observed_at=traversal.NOW)))
        a_job = next(one for one in snapshot["jobs"] if one["job_id"] == "job-a")
        stage = next(one for one in a_job["stages"] if one["kind"] == "implementation")
        self.assertEqual(stage["inbox_delivery"]["refused"], {held.first: reason})
        self.assertNotIn(held.first, stage["inbox_delivery"]["attempts"])
        view = job_observation.stage_view(stage, snapshot["observed_at"], a_job)
        text = "\n".join(job_observation.attempt_lines(view, detail=True))
        self.assertIn("inbox acknowledgement refused: inbox evidence names a sequence not published to this attempt", text)
        self.assertIn("fetch cursor unchanged", text)
        self.assertIn("inbox acknowledgement refused: ", "\n".join(job_tui._phase_block(view, True, 1000)))
        b_job = next(one for one in snapshot["jobs"] if one["job_id"] == "job-b")
        self.assertNotIn("refused", next(one for one in b_job["stages"] if one["kind"] == "implementation")["inbox_delivery"])
        # A later valid acknowledgement from A is still recorded; the refusal
        # remains as that attempt's history.
        os.remove(os.path.join(a_exchange.event_root, "inbox-fetched.json"))
        valid = confined.fetch(0, command_root=a_exchange.command_root, event_root=a_exchange.event_root)
        self.sweeps(held, count=1)
        self.assertEqual(worker_inbox.fetched_of(held.job, "job-a", held.first), valid["last_sequence"])
        self.assertEqual(worker_inbox.refused_of(held.job, "job-a", held.first), reason)


# Inherited traversal cases belong to tests.tools.test_stage_execution alone.
for _name in dir(traversal.TwoBoundJobsTraverseServingAndCorrection):
    if _name.startswith("test_") and _name not in vars(ContainedAcknowledgement):
        setattr(ContainedAcknowledgement, _name, None)
del _name


class TerminalInboxCatchup(TestCase):
    """Simulated provider process; real adapter, inbox and response validation."""

    def exercise(self, provider='claude', role='implementation', mode='late', outcome='proposal', missing_session=False):
        import contextlib
        import json
        import tempfile
        from pathlib import Path
        import claude_agent
        import codex_agent
        import worker_inbox as inbox
        import worker_response
        if role == 'research' and outcome == 'proposal':
            outcome = 'research'
        if role in ('review', 'design-review') and outcome == 'proposal':
            outcome = 'review'
        outcomes = ('research',) if role == 'research' else ('review',) if role in ('review', 'design-review') else ('proposal', 'request')
        with tempfile.TemporaryDirectory() as temporary, contextlib.ExitStack() as patches:
            root = Path(temporary)
            command, events, response = [root / name for name in ('command', 'events', 'response')]
            for path in (command, events, response, response / 'attachments'):
                path.mkdir()
            (command / '.inbox.json').write_text(json.dumps({'attempt_id': 'attempt'}))
            (command / '.inbox-start.json').write_text(json.dumps({'entries': [], 'last_sequence': 0}))
            patches.enter_context(inbox.channel(str(command), str(events)))
            patches.enter_context(mock.patch.object(worker_response, 'ROOT', str(response)))
            agent = (claude_agent.ClaudeAgent if provider == 'claude' else codex_agent.CodexAgent)()
            agent._seen = {'role': role}
            calls = []
            initial = [provider, *(('--print', '--output-format', 'json') if provider == 'claude' else ('exec', '--json'))]
            def run(argv, **kwargs):
                calls.append((argv, kwargs))
                count = len(calls)
                if mode != 'empty' and count == 1:
                    for number, kind in ((1, 'main.note'), (2, 'main.ruling')):
                        entry = dict(sequence=number, message_id='m'+str(number), author='owner', kind=kind,
                                     body={'text': 'new ruling', 'supersedes': [], 'withdrawal': False} if number == 2 else 'new note', phase=None)
                        (command / f'.inbox-{number}.json').write_text(json.dumps({'attempt_id': 'attempt', 'entry': entry}))
                names = []
                if mode == 'caught-up' or (mode in ('late', 'race') and count >= 2):
                    page = inbox.fetch(0)
                    self.assertEqual(inbox.fetch(page['last_sequence'])['entries'], [])
                    ruling = inbox.rulings()
                    self.assertEqual(inbox.rulings(ruling['last_sequence'])['entries'], [])
                    report = dict(last_sequence_read=page['last_sequence'], last_ruling_sequence_read=ruling['last_sequence'],
                                  entries=[dict(sequence=entry['sequence'], disposition='applied', reason='updated candidate') for entry in page['entries']])
                    if role != 'research':
                        (response / inbox.CATCHUP_ATTACHMENT).write_text(json.dumps(report))
                    names.append(inbox.CATCHUP_ATTACHMENT)
                body = {'category': 'other', 'reason': 'fixture unable', 'step': 'fixture', 'test_ids': []} if outcome == 'unable' else {}
                if outcome == 'review':
                    body = dict(schema='baton.review-report/1', verdict='accepted', findings='fixture reviewed')
                elif outcome == 'request':
                    body = dict(kind='clarification-request', body='Which accepted option?', evidence=[], continuation='apply the answer')
                if role == 'research':
                    import research_submission
                    arguments = {'findings': 'fixture findings'} if outcome == 'research' else {'unable': body}
                    if names:
                        arguments['inbox_catchup'] = report
                        # The submission tool owns the response attachment bytes.
                    research_submission.submit(arguments)
                else:
                    (response / 'response.json').write_text(json.dumps(dict(schema=worker_response.SCHEMA, outcome=outcome, body=body, attachments=names)))
                if mode == 'race' and count == 2:
                    entry = dict(sequence=3, message_id='m3', author='owner', kind='main.note', body='posted during catch-up', phase=None)
                    (command / '.inbox-3.json').write_text(json.dumps({'attempt_id': 'attempt', 'entry': entry}))
                if provider == 'claude':
                    raw = json.dumps(dict(type='result', subtype='success', is_error=False, session_id=None if missing_session else 'session-1')).encode()
                else:
                    raw = b'\n'.join(json.dumps(event).encode() for event in (
                        {'type': 'thread.started', 'thread_id': 'bad/session' if missing_session else 'session-1'}, {'type': 'turn.started'},
                        {'type': 'turn.completed', 'usage': dict.fromkeys(('input_tokens', 'cached_input_tokens', 'cache_write_input_tokens', 'output_tokens', 'reasoning_output_tokens'), 0)})) + b'\n'
                return 0, raw, False
            for name, value in (('_context_bound', None), ('_provider_selection', None), ('_bound_activity', None), ('_revalidated_environment', {})):
                patches.enter_context(mock.patch.object(agent, name, return_value=value))
            patches.enter_context(mock.patch.object(agent, 'provider_argv', side_effect=lambda prompt: initial + [prompt]))
            patches.enter_context(mock.patch.object(agent, '_ran_provider', side_effect=run))
            result = agent._provider({}, str(root), None, {}, prompt='task', outcomes=outcomes)
            if missing_session:
                self.assertFalse(result['ok'])
                self.assertEqual(len(calls), 1)
                self.assertIn('terminal response not accepted', result['why'])
                self.assertIn(inbox.EXIT_ATTACHMENT, agent._response_manifest)
                observed = json.loads((response / inbox.EXIT_ATTACHMENT).read_text())
                self.assertTrue(observed['unread_at_exit'])
                return observed
            self.assertTrue(result['ok'], result)
            final, files = worker_response.collect(str(response), outcomes)
            observed = json.loads(files[inbox.EXIT_ATTACHMENT])
            self.assertEqual(observed['continuation_turns'], {'late': 1, 'race': 2, 'ignored': 2, 'caught-up': 0, 'empty': 0}[mode])
            self.assertEqual(observed['unread_at_exit'], mode == 'ignored')
            self.assertEqual(observed['last_sequence_read'], 3 if mode == 'race' else 2 if mode in ('late', 'caught-up') else 0)
            self.assertEqual(final['outcome'], outcome)
            self.assertEqual(len(calls), 1 + observed['continuation_turns'])
            for argv, options in calls[1:]:
                self.assertIn('--resume' if provider == 'claude' else 'resume', argv)
                self.assertIn('session-1', argv)
                self.assertTrue('new ruling' in argv[-1] or 'posted during catch-up' in argv[-1])
                self.assertLessEqual(options['seconds'], calls[0][1]['seconds'])
            if mode == 'ignored':
                self.assertNotIn(inbox.CATCHUP_ATTACHMENT, files)  # no fabricated handling
                self.assertEqual(observed['missing_entries'], 2)
            # The intent guards re-entry before any additional provider call.
            if observed['continuation_turns']:
                repeated = agent._provider({}, str(root), None, {}, prompt='task', outcomes=outcomes)
                self.assertFalse(repeated['ok'])
                self.assertEqual(len(calls), 1 + observed['continuation_turns'])
            return observed

    def test_late_ignored_caught_up_and_empty_for_every_role_and_both_adapters(self):
        for provider in ('claude', 'codex'):
            for role in ('design', 'design-review', 'implementation', 'review', 'research'):
                for mode in ('late', 'race', 'ignored', 'caught-up', 'empty'):
                    with self.subTest(provider=provider, role=role, mode=mode):
                        self.exercise(provider, role, mode)

    def test_unable_is_also_checked_before_acceptance(self):
        for provider in ('claude', 'codex'):
            self.exercise(provider, mode='late', outcome='unable')

    def test_requests_are_checked_and_missing_session_refuses_acceptance(self):
        for provider in ('claude', 'codex'):
            self.exercise(provider, outcome='request')
            self.exercise(provider, missing_session=True)

    def test_same_session_vector_never_uses_latest(self):
        import worker_inbox as inbox
        self.assertEqual(inbox.resume_argv(['claude', '--session-id', 'abc', 'prompt'], 'claude', 'abc', 'next'),
                         ['claude', '--resume', 'abc', 'next'])
        for session in (None, '', '--last', '../foreign', 'a b'):
            with self.assertRaises(ValueError):
                inbox.resume_argv(['codex', 'exec', 'prompt'], 'codex', session, 'next')

    def test_continuation_reservation_refuses_uncertain_replay(self):
        import tempfile
        import worker_inbox as inbox
        with tempfile.TemporaryDirectory() as root:
            inbox.reserve_catchup(root, 1)
            with self.assertRaises(FileExistsError):
                inbox.reserve_catchup(root, 1)

    def test_help_describes_live_posting(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[2] / 'tools/job_thread.py').read_text()
        self.assertNotIn('with services stopped', source)
        self.assertIn('while services run or are stopped', source)


class InboxHandlingClaims(TestCase):
    def test_claim_validation_separates_main_rulings_and_handling(self):
        import json
        import tempfile
        from pathlib import Path
        import worker_inbox as inbox
        import worker_response
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            command, events, out = [root / part for part in ('command', 'events', 'out')]
            for path in (command, events, out, out / 'attachments'):
                path.mkdir()
            (command / '.inbox.json').write_text('{"attempt_id":"attempt"}')
            (command / '.inbox-start.json').write_text('{"entries":[],"last_sequence":0}')
            for number, kind in ((3, 'main.note'), (7, 'main.ruling')):
                entry = dict(sequence=number, message_id=str(number), author='owner', kind=kind, phase=None,
                             body={'text': 'rule', 'supersedes': []} if number == 7 else 'note')
                (command / f'.inbox-{number}.json').write_text(json.dumps(dict(attempt_id='attempt', entry=entry)))
            response = dict(schema=worker_response.SCHEMA, outcome='proposal', body={}, attachments=[inbox.CATCHUP_ATTACHMENT])
            (out / 'response.json').write_text(json.dumps(response))
            def observe(cursor=7, ruling=7, entries=(), **extra):
                (out / inbox.CATCHUP_ATTACHMENT).write_text(json.dumps(dict(last_sequence_read=cursor,
                    last_ruling_sequence_read=ruling, entries=list(entries), **extra)))
                with inbox.channel(str(command), str(events)):
                    return inbox.catchup_state(str(out), ('proposal',))
            claims = [dict(sequence=3, disposition='not-applicable', reason='outside selected scope'),
                      dict(sequence=7, disposition='escalated', reason='conflicting active rulings')]
            self.assertFalse(observe(entries=claims)['needs_catchup'])
            self.assertEqual(observe()['missing_entries'], 2)  # read != action
            self.assertEqual(observe(ruling=0, entries=claims)['missing_entries'], 1)
            self.assertTrue(observe(cursor=8, entries=claims)['invalid'])
            self.assertTrue(observe(cursor=True)['invalid'])
            self.assertTrue(observe(entries=claims + claims)['invalid'])
            self.assertTrue(observe(extra='not a contract member')['invalid'])
            self.assertFalse((events / 'inbox-fetched.json').exists())  # adapter did not impersonate a fetch
            (command / '.inbox-start.json').write_text('{"entries":[],"last_sequence":7}')
            self.assertFalse(observe()['needs_catchup'])  # historical entries require cursors, not new dispositions

    def test_research_inbox_tool_pages_both_streams_without_a_shell(self):
        import io
        import json
        import tempfile
        from pathlib import Path
        import research_submission as server
        import worker_inbox as inbox
        with tempfile.TemporaryDirectory() as temporary:
            command, events = Path(temporary, 'command'), Path(temporary, 'events')
            command.mkdir(); events.mkdir()
            (command / '.inbox.json').write_text('{"attempt_id":"research"}')
            entry = dict(sequence=1, message_id='rule', author='owner', kind='main.ruling', phase=None,
                         body={'text': 'read this', 'supersedes': []})
            (command / '.inbox-1.json').write_text(json.dumps(dict(attempt_id='research', entry=entry)))
            def read(after, rulings):
                request = dict(jsonrpc='2.0', id=1, method='tools/call',
                               params=dict(name='inbox', arguments=dict(after=after, rulings=rulings)))
                out = io.StringIO()
                server.serve(io.BytesIO(json.dumps(request).encode() + b'\n'), out)
                return json.loads(json.loads(out.getvalue())['result']['content'][0]['text'])
            with inbox.channel(str(command), str(events)):
                for rulings in (False, True):
                    page = read(0, rulings)
                    self.assertEqual(page['entries'][0]['message_id'], 'rule')
                    self.assertEqual(read(page['last_sequence'], rulings)['entries'], [])

    def test_codex_resume_receipts_refuse_policy_drift_and_extra_turns(self):
        import copy
        from baton_v12.provider_policy import attribution
        prefix = ['codex', 'exec', '--json', '--model', 'selected']
        common = dict(selection_digest='selection', phase='implementation', evidenced_cli_build='build',
                      environment_policy={'HOME': 'owned'}, environment_validated=True, context_label={'role': 'implementation'})
        turn = dict(common, argv_prefix=prefix[:2] + ['resume'] + prefix[2:] + ['session'],
                    prompt_digest='sha256:' + 'a' * 64, argv_digest='sha256:' + 'b' * 64,
                    prompt_bytes=10, status=0, observation='complete')
        receipt = dict(common, session_id='session', continuations=[turn])
        self.assertTrue(attribution._continuations_valid(receipt, prefix))
        for key, value in (('argv_prefix', prefix + ['--last']), ('status', 1), ('observation', 'rerouted'),
                           ('environment_policy', {'HOME': 'foreign'}), ('prompt_digest', 'invalid')):
            changed = copy.deepcopy(receipt)
            changed['continuations'][0][key] = value
            self.assertFalse(attribution._continuations_valid(changed, prefix), key)
        self.assertFalse(attribution._continuations_valid(dict(receipt, continuations=[turn] * 3), prefix))
