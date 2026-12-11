"""Owner Work posts use the real inbox journal and read-only worker exchange.

Stores and delivery are real; the single running-provider case uses the normal
provider seam deterministically, without a live provider or engine.
"""
import io
import json
import os
from pathlib import Path
from unittest import mock

from baton_v12.authority.catalog import _Owner
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import JobStore, main_thread, worker_inbox
from baton_v12.worker_manager import exchange
from tests.job_manager import test_native_handoffs as fixture
from tests.job_manager.fixtures import WORK_A, admitted_submit, job, stage, submission
from tests.tools import test_native_handoffs as composed_fixture


class WorkThreadDelivery(fixture.HandoffCase):
    def actor(self):
        return dict(authority_uuid=self.AUTHORITY, participant=fixture.OWNER,
                    principal=self.authority.principal_of(fixture.OWNER), uid=os.getuid())

    def owner(self):
        return _Owner(**self.actor(), sources=())

    def open_thread(self, work=WORK_A, thread='owner'):
        return self.authority.open_work_thread(self.owner(), work=work, thread=thread,
                                              operation_id='open-' + work + '-' + thread)

    def post(self, text, operation, work=WORK_A, thread='owner'):
        return self.authority.post_work_discussion(self.owner(), work=work, thread=thread,
                                                  body=text, operation_id=operation)

    def note(self, text):
        return main_thread.note(self.jobs, self.authority, 'job-a', text,
                                actor=self.actor(), operation_id=text)

    def test_combined_cursor_paging_replay_and_restart(self):
        self.open_thread()
        first = self.note('main first')
        main_page = worker_inbox.read(self.jobs, self.authority, 'job-a')
        post = self.post('Work ruling', 'work-first')
        page = worker_inbox.read(self.jobs, self.authority, 'job-a', after=main_page['last_sequence'], limit=1)
        entry = page['entries'][0]
        self.assertGreater(entry['sequence'], main_page['last_sequence'])
        self.assertEqual(entry['author'], fixture.OWNER)
        self.assertEqual(entry['body'], {'text': 'Work ruling', 'supersedes': []})
        self.assertEqual(entry['origin'], {'kind': 'work-thread', 'work_id': WORK_A, 'thread': 'owner'})
        self.assertEqual(self.post('Work ruling', 'work-first'), post)
        second = self.note('main later')
        self.open_thread(thread='another')
        self.post('another thread', 'work-second', thread='another')
        all_entries = worker_inbox.read(self.jobs, self.authority, 'job-a')['entries']
        self.assertEqual([one['message_id'] for one in all_entries[:3]],
                         [first['message_id'], entry['message_id'], second['message_id']])
        collected, cursor = [], 0
        while True:
            one = worker_inbox.read(self.jobs, self.authority, 'job-a', after=cursor, limit=1)
            if not one['entries']:
                break
            collected.extend(one['entries'])
            cursor = one['last_sequence']
        self.assertEqual(collected, all_entries)
        self.assertEqual(len({one['message_id'] for one in collected}), 4)
        self.assertEqual([one['message_id'] for one in main_thread.read(self.jobs, self.authority, 'job-a')['entries']],
                         [first['message_id'], second['message_id']])
        self.jobs.close()
        self.jobs = JobStore.open(os.path.join(self.root, 'handoff-jobs.sqlite3'), authority_uuid=self.AUTHORITY,
                                  incarnation='restarted', clock=self.clock)
        self.addCleanup(self.jobs.close)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a')['entries'], collected)
        self.assertEqual(worker_inbox.read(self.jobs, self.authority, 'job-a', after=cursor)['entries'], [])

    def test_phase_start_every_attempt_and_job_of_only_this_work(self):
        import worker_inbox as confined
        self.open_thread()
        self.post('before any attempt', 'pre-start')
        admitted_submit(self.jobs, submission('same-work', [job('job-b', [stage(work_id=WORK_A)])]))
        foreign = self.AUTHORITY[:8] + '-W99999'
        self.authority.create_work(foreign, 'impl', operation_id='foreign-work', contract='baton.v12.contract/1')
        self.open_thread(work=foreign)
        self.post('foreign Work secret', 'foreign-post', work=foreign)
        for job_id in ('job-a', 'job-b'):
            for role in ('implementation', 'review'):
                attempt = job_id + '-' + role
                start = worker_inbox.phase_start(self.jobs, self.authority, job_id, attempt)
                self.assertEqual([one['body']['text'] for one in start['entries']], ['before any attempt'])
                delivery = exchange.materialize(os.path.join(self.root, attempt), attempt_id=attempt, workspace_group=self.group)
                worker_inbox.exchange_tick(self.jobs, self.authority, job_id, delivery)
                page = confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)
                self.assertEqual(page, start)
                rules = confined.rulings(command_root=delivery.command_root)
                self.assertEqual(rules['entries'][0]['status'], 'active')
                self.assertEqual(confined.rulings(rules['last_sequence'], command_root=delivery.command_root)['entries'], [])
                for path in Path(delivery.command_root).glob('.inbox*.json'):
                    self.assertNotIn('foreign Work secret', path.read_text())
                    self.assertNotIn('authority_uuid', path.read_text())
        frozen = worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'job-a-implementation')
        self.post('later guidance', 'later')
        self.assertEqual(worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'job-a-implementation'), frozen)
        self.assertEqual(len(worker_inbox.phase_start(self.jobs, self.authority, 'job-a', 'next-attempt')['entries']), 2)

    def test_worker_messages_are_not_owner_rulings_and_posts_require_owner(self):
        import worker_inbox as confined
        from baton_v12.authority.errors import Refusal
        self.open_thread()
        with self.assertRaises(Refusal):
            self.authority.post_work_discussion(self.producer, work=WORK_A, thread='owner',
                                                body='worker is not owner', operation_id='not-owner')
        self.yielded()
        before = worker_inbox.read(self.jobs, self.authority, 'job-a')
        self.assertTrue(before['entries'])
        self.assertTrue(all(one['kind'] != main_thread.RULING for one in before['entries']))
        self.post('owner decision', 'owner-only')
        delivery = exchange.materialize(os.path.join(self.root, 'nonowner'), attempt_id='nonowner', workspace_group=self.group)
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        rules = confined.rulings(command_root=delivery.command_root)['entries']
        self.assertEqual([one['author'] for one in rules], [fixture.OWNER])
        self.assertEqual([one['body']['text'] for one in rules], ['owner decision'])
        self.assertEqual(confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)['entries'][:-1], before['entries'])

    def test_bounded_pages_and_oversize_post_refuses_instead_of_empty_success(self):
        import worker_inbox as confined
        self.open_thread()
        for number in range(5):
            self.post(str(number) + 'x' * 16380, 'large-' + str(number))
        delivery = exchange.materialize(os.path.join(self.root, 'bounded'), attempt_id='bounded', workspace_group=self.group)
        worker_inbox.exchange_tick(self.jobs, self.authority, 'job-a', delivery)
        for read in (lambda cursor: worker_inbox.read(self.jobs, self.authority, 'job-a', after=cursor),
                     lambda cursor: confined.fetch(cursor, command_root=delivery.command_root, event_root=delivery.event_root),
                     lambda cursor: confined.rulings(cursor, command_root=delivery.command_root)):
            cursor, entries = 0, []
            while True:
                page = read(cursor)
                self.assertLessEqual(len(json.dumps(page).encode()), worker_inbox.MAX_BYTES)
                if not page['entries']:
                    break
                entries.extend(page['entries'])
                cursor = page['last_sequence']
            self.assertEqual(len(entries), 5)
        self.post('escaped ' + '\x00' * 12000, 'oversize')
        with self.assertRaisesRegex(ContractRefusal, 'exceeds the inbox byte bound'):
            worker_inbox.read(self.jobs, self.authority, 'job-a', after=cursor)


class RunningWorkPost(composed_fixture.HandoffJobCase):
    def test_work_post_reaches_running_provider_without_new_attempt(self):
        from tools import instance, job_manager, work_annotations
        from baton_v12.job_manager import episodes
        import worker_inbox as confined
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
        instance.publish(places['deployment'], {'workers': []})
        held = self.started()
        live = episodes.live_of(held.job, 'job-a/implementation')
        work_id = held.job._connection.execute("SELECT work_id FROM stages WHERE stage_id='job-a/implementation'").fetchone()[0]
        original, posted = self.provider, []
        def command(arguments):
            output = io.StringIO()
            status = (work_annotations.main(arguments[1:], stream=output) if arguments[0] == 'work'
                      else job_manager.main(arguments, clock=lambda: composed_fixture.fixtures.NOW, stream=output))
            self.assertEqual(status, 0, output.getvalue())
        def provider(*args, **kwargs):
            invoke = original(*args, **kwargs)
            def run(argv, **options):
                if argv[0] == 'claude' and '--version' not in argv and not posted:
                    command(['thread', 'note', '--instance', places['instance'], '--job', 'job-a',
                             '--operation', 'live-main', '--body', 'main while running'])
                    held.composed._inbox_tick()
                    delivery = self.worker_of(held.composed, 'implementation')._adopted(dict(live, job_id='job-a', kind='implementation')).exchange
                    first = confined.fetch(0, command_root=delivery.command_root, event_root=delivery.event_root)
                    command(['work', 'open-thread', '--instance', places['instance'], '--work', work_id, '--thread', 'owner', '--operation-id', 'live-open'])
                    command(['work', 'post', '--instance', places['instance'], '--work', work_id, '--thread', 'owner', '--operation-id', 'live-post', '--body', 'Work while running'])
                    posted.append(True)
                    held.composed._inbox_tick()
                    self.assertEqual(episodes.live_of(held.job, 'job-a/implementation'), live)
                    page = confined.fetch(first['last_sequence'], command_root=delivery.command_root, event_root=delivery.event_root)
                    self.assertEqual([one['body']['text'] for one in page['entries']], ['Work while running'])
                    self.assertEqual(page['entries'][0]['origin']['work_id'], work_id)
                    self.assertEqual(confined.fetch(page['last_sequence'], command_root=delivery.command_root, event_root=delivery.event_root)['entries'], [])
                    rules = confined.rulings(command_root=delivery.command_root)
                    self.assertEqual(rules['entries'][0]['message_id'], page['entries'][0]['message_id'])
                    self.assertEqual(rules['entries'][0]['status'], 'active')
                return invoke(argv, **options)
            return run
        with mock.patch.object(self, 'provider', provider):
            self.assertEqual(self.turn(held.control, 'implementation', held.attempt_id, held.roots,
                                      edits={'harness.py': "print('Work delivery observed')\n"}), 0)
        self.assertEqual(posted, [True])
