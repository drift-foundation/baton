"""Disposable installed-host commands against the real Authority catalog."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.authority import store as store_module
from tools import instance, project_catalog, stack_command


class ProjectCatalog(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.root.chmod(0o700)
        self.places = instance.layout(self.root)
        Path(self.places['stores']).mkdir()
        self.authority_uuid = uuid4().hex
        with Authority.create(self.places['authority_store'], authority_uuid=self.authority_uuid) as authority:
            authority.bind_endpoint('baton.slaw', 'principal:slawomir')
        Path(self.places['job_store']).touch()
        Path(self.places['distro']).mkdir()
        Path(self.places['command']).write_text('fixture runtime; never executed\n')
        Path(self.places['install_inputs']).write_text(json.dumps({'owner_participant': 'baton.slaw'}))
        self.source = str(self.root / 'installed-source')
        Path(self.source).mkdir()
        self.deployment = {'workers': [{'worker_id': 'implementation', 'deployment': {'nominated_source': self.source}}]}
        Path(self.places['deployment']).write_text(json.dumps(self.deployment))
        selected = instance.emit(self.root, authority_uuid=self.authority_uuid, identity={'fixture': True},
                                 runtime=instance.manifest(self.places['distro']), now=1)
        instance.create(self.places['instance'], selected)
        self.team, self.first, self.second = (str(uuid4()) for _ in range(3))

    def call(self, verb, *, expected=0, **operands):
        argv = [verb, '--instance', self.places['instance']]
        for key, value in operands.items():
            argv.extend(['--request-id' if key == 'operation_id' else '--' + key.replace('_', '-'), value])
        output = io.StringIO()
        self.assertEqual(project_catalog.main(argv, stream=output), expected, output.getvalue())
        return json.loads(output.getvalue()) if expected == 0 else output.getvalue()

    def team_register(self):
        return self.call('register-team', team=self.team, name='Baton', operation_id='team')

    def register(self, project=None, name='Baton-v12', operation_id='register', **changes):
        args = dict(project=project or self.first, name=name, operation_id=operation_id, team=self.team, source=self.source)
        args.update(changes)
        return self.call('register-project', **args)

    def test_two_projects_share_team_and_source_restart_and_exact_replay(self):
        team_receipt = self.team_register()
        first = self.register()
        second = self.register(self.second, 'Baton-v13', 'second')
        self.assertNotEqual(first['project_uuid'], second['project_uuid'])
        # Every call opens and closes the real store; no in-memory catalog survives.
        self.assertEqual(self.team_register(), team_receipt)
        self.assertEqual(self.register(), first)
        self.assertEqual(self.register(self.second, 'Baton-v13', 'second'), second)
        rows = self.call('list-projects')
        self.assertEqual(len(rows), 2)
        self.assertEqual({row['team_uuid'] for row in rows}, {self.team})
        self.assertEqual({row['source'] for row in rows}, {self.source})
        self.assertEqual(self.call('list-teams')[0]['team_uuid'], self.team)
        self.assertEqual(first['actor']['principal'], 'principal:slawomir')

    def test_duplicate_names_rename_history_and_original_receipt(self):
        self.team_register()
        original = self.register()
        self.register(self.second, 'Baton-v12', 'second')
        rename = self.call('rename-project', project=self.first, name='Baton-renamed', operation_id='rename')
        self.assertEqual(rename['previous_name'], 'Baton-v12')
        self.assertEqual(self.call('rename-project', project=self.first, name='Baton-renamed', operation_id='rename'), rename)
        self.assertEqual(self.register(), original)
        row = self.call('show-project', project=self.first)
        self.assertEqual(row['display_name'], 'Baton-renamed')
        self.assertEqual(row['history'], [original, rename])
        self.assertEqual(row['registration_operation'], 'register')
        self.assertEqual(row['team_uuid'], self.team)
        self.assertEqual(row['source'], self.source)

    def test_conflicting_operation_reuse_and_uuid_reuse_have_no_effects(self):
        self.team_register()
        self.register()
        before = self.call('show-project', project=self.first)
        for changes in ({'name': 'different'}, {'project': self.second}, {'operation_id': 'different-op'}):
            with self.subTest(changes=changes):
                self.register(expected=2, **changes)
        self.call('rename-project', project=self.first, name='oops', operation_id='register', expected=2)
        self.assertEqual(self.call('show-project', project=self.first), before)
        self.assertEqual(len(self.call('list-projects')), 1)
        with Authority.open_readonly(self.places['authority_store']) as authority:
            self.assertIsNone(authority.operation_result('different-op'))

    def test_invalid_operands_refuse_without_records(self):
        self.team_register()
        for changes in ({'team': str(uuid4())}, {'name': ' \n\t'}, {'source': '/not-installed'},
                        {'project': 'not-a-uuid'}, {'project': '00000000-0000-1000-8000-000000000000'},
                        {'source': self.source + '/../installed-source'}):
            with self.subTest(changes=changes):
                self.register(expected=2, **changes)
        self.assertEqual(self.call('list-projects'), [])
        with Authority.open_readonly(self.places['authority_store']) as authority:
            self.assertIsNone(authority.operation_result('register'))
        self.call('rename-project', project=self.first, name='unknown', operation_id='rename', expected=2)
        self.call('register-team', team=str(uuid4()), name=' ', operation_id='bad-team', expected=2)

    def test_unauthorized_os_identity_refuses_before_writable_open(self):
        for verb, operands in (
            ('register-team', dict(team=self.team, name='Baton', operation_id='team')),
            ('register-project', dict(project=self.first, name='Baton', team=self.team, source=self.source, operation_id='project')),
            ('rename-project', dict(project=self.first, name='Other', operation_id='rename'))):
            with self.subTest(verb=verb), mock.patch('tools.manual_job.os.getuid', return_value=os.getuid() + 1), \
                    mock.patch.object(Authority, 'open', side_effect=AssertionError('unauthenticated writable open')):
                self.call(verb, expected=2, **operands)
        self.assertEqual(self.call('list-teams'), [])
        self.assertEqual(self.call('list-projects'), [])

    def test_caller_actor_and_worker_session_cannot_mutate_catalog(self):
        with Authority.open(self.places['authority_store']) as authority:
            for actor in ('baton.slaw', {'participant': 'baton.slaw'}, None):
                with self.assertRaises(Refusal):
                    authority.register_team(actor, self.team, 'Baton', operation_id='forged')
            self.assertEqual(authority.catalog_teams(), [])
        with redirect_stdout(io.StringIO()), mock.patch('sys.stderr', io.StringIO()):
            with self.assertRaises(SystemExit):
                project_catalog.main(['register-team', '--instance', self.places['instance'], '--team', self.team,
                                      '--name', 'Baton', '--request-id', 'team', '--actor', 'baton.slaw'])
        from baton_v12.authority.session import Session
        self.assertFalse(hasattr(Session, 'register_project'))
        self.assertFalse(hasattr(Session, 'register_team'))

    def test_untrusted_owner_configuration_refuses_before_mutation(self):
        Path(self.places['install_inputs']).write_text('{}')
        self.call('register-team', team=self.team, name='Baton', operation_id='team', expected=2)
        self.assertEqual(self.call('list-teams'), [])

    def test_source_must_be_present_in_owner_controlled_deployment(self):
        self.team_register()
        Path(self.places['deployment']).write_text(json.dumps({'workers': []}))
        self.register(expected=2)
        Path(self.places['deployment']).write_text(json.dumps(self.deployment))
        Path(self.source).rmdir()
        self.register(expected=2)
        self.assertEqual(self.call('list-projects'), [])

    def test_readback_is_readonly_and_packaged_dispatch_reaches_command(self):
        self.team_register()
        receipt = self.register()
        with mock.patch.object(Authority, 'open', side_effect=AssertionError('read opened writable store')):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(stack_command.main(['catalog', 'show-project', '--instance', self.places['instance'],
                                                    '--project', self.first]), 0)
            self.assertEqual(json.loads(output.getvalue())['history'], [receipt])

    def test_existing_store_compatibility_and_readonly_does_not_install_tables(self):
        legacy = str(self.root / 'legacy.sqlite3')
        old_schema = store_module.SCHEMA.split('CREATE TABLE IF NOT EXISTS catalog_team')[0]
        with mock.patch.object(store_module, 'SCHEMA', old_schema):
            with Authority.create(legacy, authority_uuid=self.authority_uuid) as authority:
                authority.bind_endpoint('baton.slaw', 'principal:legacy-owner')
                receipt = authority.create_work('0123abcd-W7', 'impl', operation_id='legacy-create')
        before = Path(legacy).read_bytes()
        with Authority.open_readonly(legacy) as authority:
            self.assertEqual(authority.catalog_projects(), [])
            self.assertEqual(authority.catalog_teams(), [])
            self.assertEqual(authority.principal_of('baton.slaw'), 'principal:legacy-owner')
            self.assertEqual(authority.operation_result('legacy-create'), receipt)
            self.assertIsNone(authority.work_capture('0123abcd-W7'))
            self.assertIsNone(authority.work_project('0123abcd-W7'))
        self.assertEqual(Path(legacy).read_bytes(), before)
        with Authority.open(legacy) as authority:
            self.assertEqual(authority.create_work('0123abcd-W7', 'impl', operation_id='legacy-create'), receipt)
            self.assertEqual(authority.catalog_projects(), [])
            self.assertEqual(authority.principal_of('baton.slaw'), 'principal:legacy-owner')
            self.assertEqual(authority.operation_result('legacy-create'), receipt)
        with Authority.open_readonly(legacy) as authority:
            self.assertEqual(authority.catalog_projects(), [])

    def test_concurrent_registration_one_uuid_has_one_winner(self):
        self.team_register()
        command = [sys.executable, '-B', '-m', 'tools.stack_command', 'catalog', 'register-project',
                   '--instance', self.places['instance'], '--project', self.first, '--name', 'Baton-v12',
                   '--team', self.team, '--source', self.source, '--request-id']
        children = [subprocess.Popen(command + [operation], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    for operation in ('racer-a', 'racer-b')]
        try:
            results = [(child, child.communicate(timeout=30)) for child in children]
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        self.assertEqual(sorted(child.returncode for child, _ in results), [0, 2], results)
        self.assertEqual(len(self.call('list-projects')), 1)
        self.assertEqual(len(self.call('show-project', project=self.first)['history']), 1)

    def test_rename_conflict_and_blank_preserve_history(self):
        self.team_register()
        self.register()
        renamed = self.call('rename-project', project=self.first, name='Renamed', operation_id='rename')
        self.call('rename-project', project=self.first, name='Different', operation_id='rename', expected=2)
        self.call('rename-project', project=self.first, name=' ', operation_id='blank', expected=2)
        self.assertEqual(self.call('show-project', project=self.first)['history'][-1], renamed)
        self.assertEqual(len(self.call('show-project', project=self.first)['history']), 2)

    def test_exact_replay_survives_source_withdrawal_without_new_effects(self):
        self.team_register()
        original = self.register()
        Path(self.places['deployment']).write_text(json.dumps({'workers': []}))
        self.assertEqual(self.register(), original)
        self.register(self.second, operation_id='new', expected=2)
        self.assertEqual(len(self.call('list-projects')), 1)

    def test_owner_capability_is_authority_bound_and_readonly_cannot_write(self):
        from dataclasses import replace
        selector = instance.read(self.places['instance'])
        owner = project_catalog._authenticate(selector, self.places['instance'])
        with Authority.open(self.places['authority_store']) as authority:
            with self.assertRaises(Refusal):
                authority.register_team(replace(owner, authority_uuid=uuid4().hex), self.team, 'Baton', operation_id='foreign')
        with Authority.open_readonly(self.places['authority_store']) as authority:
            with self.assertRaises(Refusal):
                authority.register_team(owner, self.team, 'Baton', operation_id='readonly')
            self.assertEqual(authority.catalog_teams(), [])

    def capture_setup(self):
        self.team_register()
        self.register()
        return project_catalog._authenticate(instance.read(self.places['instance']), self.places['instance'])

    def capture_args(self, **changes):
        args = dict(project_uuid=self.first, source=self.source, display_name='Investigate later',
                    objective='Preserve this exact objective.\nSecond line.', labels=['Later', 'topic.a'],
                    operation_id=str(uuid4()))
        args.update(changes)
        return args

    def test_capture_two_parked_works_survive_restart_with_idle_capacity(self):
        from baton_v12.authority import V12
        from baton_v12.job_manager import JobStore, activate_pool, pool_workers, allocation_rows, stage_rows, job_rows
        from tests.job_manager import test_scheduling as scheduling
        owner = self.capture_setup()
        # Real pool/store owners; no provider or engine is invoked by capture.
        with JobStore.open(self.places['job_store'], authority_uuid=self.authority_uuid,
                           incarnation='capture-test', clock=lambda: scheduling.NOW) as jobs:
            document = scheduling.pool(workers=[scheduling.worker('idle', 'implementation', 'baton.idle', ['implementation'])])
            activate_pool(jobs, document, scheduling.principals(document))
            self.assertEqual(len(pool_workers(jobs)), 1)
            self.assertEqual(allocation_rows(jobs), [])
            before_jobs = Path(self.places['job_store']).read_bytes()
            receipts = []
            with Authority.open(self.places['authority_store']) as authority:
                authority.certify_contract(V12)
                authority.add_route_handler('parked', 'baton.idle')
                for _ in range(2):
                    receipts.append(authority.capture_work(owner, **self.capture_args()))
            self.assertNotEqual(receipts[0]['work_id'], receipts[1]['work_id'])
            with Authority.open(self.places['authority_store']) as authority:
                for receipt in receipts:
                    work_id = receipt['work_id']
                    self.assertEqual(authority.work_capture(work_id), receipt)
                    self.assertEqual(authority.work_project(work_id), receipt)
                    self.assertEqual(receipt['objective_revision'], 1)
                    self.assertEqual(receipt['objective'], self.capture_args()['objective'])
                    self.assertEqual(receipt['project_uuid'], self.first)
                    self.assertNotIn('job_id', receipt)
                    work = authority.project_work(work_id)
                    self.assertEqual((work['status'], work['phase'], work['ready']), ('open', 'parked', False))
                    self.assertEqual(work['labels'], ['later', 'topic.a'])
                    with self.assertRaisesRegex(Refusal, 'parked'):
                        authority.session('baton.idle').claim({'work_id': work_id, 'operation_id': str(uuid4())})
                    self.assertIsNone(authority.assignment_of(work_id))
                    self.assertEqual(authority.assignment_events(work_id), [])
            self.assertEqual(allocation_rows(jobs), [])
            self.assertEqual(stage_rows(jobs), [])
            self.assertEqual(job_rows(jobs), [])
            self.assertEqual(Path(self.places['job_store']).read_bytes(), before_jobs)
        with Authority.open_readonly(self.places['authority_store']) as authority:
            self.assertEqual([authority.work_capture(r['work_id']) for r in receipts], receipts)

    def test_capture_races_and_lost_reply_return_identical_receipt(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading
        owner = self.capture_setup()
        args = self.capture_args()
        barrier = threading.Barrier(2)
        def capture():
            with Authority.open(self.places['authority_store']) as authority:
                barrier.wait(timeout=10)
                return json.dumps(authority.capture_work(owner, **args), sort_keys=True).encode()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(capture) for _ in range(2)]
            results = [future.result(timeout=20) for future in futures]
        self.assertEqual(results[0], results[1])
        # Discard the reply and retry from a newly opened Authority.
        with Authority.open(self.places['authority_store']) as authority:
            replay = authority.capture_work(owner, **args)
            self.assertEqual(json.dumps(replay, sort_keys=True).encode(), results[0])
            self.assertEqual(authority.operation_result(args['operation_id']), replay)
            self.assertEqual(len(authority.works_with_labels(all_of=['later'])), 1)
            for change in ({'display_name': 'Changed'}, {'objective': 'Changed'}, {'labels': []},
                           {'project_uuid': self.second}, {'source': '/other'}):
                with self.subTest(change=change), self.assertRaises(Refusal):
                    authority.capture_work(owner, **dict(args, **change))
            self.assertEqual(authority.work_capture(replay['work_id']), replay)
            self.assertEqual(len(authority.works_with_labels(all_of=['later'])), 1)

    def test_an_owner_request_is_bound_whole_with_its_act_in_one_transaction(self):
        """Job 05Q (owner ruling 2026-12-16): one request id, one complete
        owner request. The owner is authenticated; the id is matched on the
        command and its FULL argument document; a new id is bound in the
        transaction of its act; anything else is answered and nothing is
        written."""
        from dataclasses import replace
        owner = self.capture_setup()
        args = self.capture_args()
        request = args['operation_id']
        asked = dict(request_id=request, verb='job create', arguments=dict(title='Parked', project=None, tier=2, fit=None))
        with Authority.open(self.places['authority_store']) as authority:
            self.assertEqual(authority.owner_request(owner, **asked), dict(state='new'))
            # A refused act leaves no binding: the id stays unused.
            with self.assertRaises(Refusal):
                authority.bind_owner_request(owner, **asked, act=lambda: authority.capture_work(owner, **dict(args, objective=' ')))
            self.assertEqual(authority.owner_request(owner, **asked), dict(state='new'))
            self.assertIsNone(authority.operation_record('owner-request:' + request))
            bound = authority.bind_owner_request(owner, **asked, attached=dict(catalog_version=2),
                                                 act=lambda: authority.capture_work(owner, **args))
            self.assertEqual((bound['state'], bound['created'], bound['value']),
                             ('bound', True, authority.work_capture(bound['value']['work_id'])))
            binding = bound['binding']
            self.assertEqual((binding['verb'], binding['arguments'], binding['attached'], binding['request_id']),
                             ('job create', asked['arguments'], dict(catalog_version=2), request))
            self.assertEqual(authority.operation_result('owner-request:' + request), binding)
            # Exactly this request: bound, and never performed twice.
            self.assertEqual(authority.owner_request(owner, **asked), dict(state='bound', binding=binding))
            again = authority.bind_owner_request(owner, **asked, act=lambda: self.fail('the act ran twice'))
            self.assertEqual((again['state'], again['created'], again['binding']), ('bound', False, binding))
            # Anything else under the id is answered `differs`, and nothing is written.
            journal = authority.operation_record('owner-request:' + request)
            for other in (dict(asked, arguments=dict(asked['arguments'], tier=None)),
                          dict(asked, arguments=dict(asked['arguments'], project=self.first)),
                          dict(asked, arguments=dict(title='Parked', tier=2, fit=None)),
                          dict(asked, verb='job revise')):
                with self.subTest(other=other):
                    self.assertEqual(authority.owner_request(owner, **other), dict(state='differs', binding=binding))
                    refused = authority.bind_owner_request(owner, **other, act=lambda: self.fail('a different request acted'))
                    self.assertEqual((refused['state'], refused['created']), ('differs', False))
            self.assertEqual(authority.operation_record('owner-request:' + request), journal)
            # An act journalled without a binding (a build before bindings, or another command) is answered, not bound.
            earlier = self.capture_args()
            captured = authority.capture_work(owner, **earlier)
            found = authority.owner_request(owner, **dict(asked, request_id=earlier['operation_id']))
            self.assertEqual((found['state'], sorted(found['acts']), found['acts']['ID']['kind'], found['acts']['ID']['state'],
                              found['acts']['ID']['operands']['display_name']),
                             ('earlier', ['ID'], 'work-capture', 'committed', captured['display_name']))
            unbound = authority.bind_owner_request(owner, **dict(asked, request_id=earlier['operation_id']),
                                                   act=lambda: self.fail('an act ran under a used id'))
            self.assertEqual((unbound['state'], unbound['created']), ('earlier', False))
            self.assertIsNone(authority.operation_record('owner-request:' + earlier['operation_id']))
            # Owner-authenticated, and a request is a document under a canonical id.
            for actor in (replace(owner, authority_uuid='0' * 32), dict(vars(owner))):
                with self.subTest(actor=type(actor).__name__), self.assertRaises(Refusal):
                    authority.owner_request(actor, **asked)
            for bad in (dict(asked, request_id='not-a-uuid'), dict(asked, verb=' '), dict(asked, arguments=['tier', 2]),
                        dict(asked, arguments=dict(tier=object()))):
                with self.subTest(bad=sorted(bad)), self.assertRaises(Refusal):
                    authority.bind_owner_request(owner, **bad)
        with Authority.open_readonly(self.places['authority_store']) as authority:
            self.assertEqual(authority.owner_request(owner, **asked), dict(state='bound', binding=binding))
            with self.assertRaises(Refusal):
                authority.bind_owner_request(owner, **dict(asked, request_id=str(uuid4())))

    def test_two_different_owner_requests_racing_for_one_id_have_one_winner(self):
        """Two processes' worth of connections bind DIFFERENT arguments under
        one request id at the same moment, each with the capture as its act:
        exactly one is bound and captures; the other is answered `differs`
        and has written nothing."""
        from concurrent.futures import ThreadPoolExecutor
        import threading
        owner = self.capture_setup()
        args = self.capture_args()
        barrier = threading.Barrier(2)

        def bind(tier):
            with Authority.open(self.places['authority_store']) as authority:
                barrier.wait(timeout=10)
                return authority.bind_owner_request(
                    owner, request_id=args['operation_id'], verb='job create', arguments=dict(title='Parked', tier=tier),
                    act=lambda: authority.capture_work(owner, **args))
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = [future.result(timeout=20) for future in [executor.submit(bind, tier) for tier in (None, 2)]]
        self.assertEqual(sorted((one['state'], one['created']) for one in results), [('bound', True), ('differs', False)])
        winner, loser = sorted(results, key=lambda one: not one['created'])
        self.assertEqual(loser['binding'], winner['binding'])
        with Authority.open_readonly(self.places['authority_store']) as authority:
            self.assertEqual(authority.operation_result('owner-request:' + args['operation_id']), winner['binding'])
            self.assertEqual(authority.operation_result(args['operation_id']), winner['value'])
            self.assertEqual(len(authority.works_with_labels(all_of=['later'])), 1)

    def test_capture_authorization_validation_and_readonly_negatives(self):
        from dataclasses import replace
        from baton_v12.authority.session import Session
        owner = self.capture_setup()
        with Authority.open(self.places['authority_store']) as authority:
            for actor in ('baton.slaw', {'participant': 'baton.slaw'}, None,
                          authority.session('baton.worker'), replace(owner, authority_uuid=uuid4().hex)):
                args = self.capture_args()
                with self.subTest(actor=type(actor).__name__), self.assertRaises(Refusal):
                    authority.capture_work(actor, **args)
                self.assertIsNone(authority.operation_result(args['operation_id']))
            for change in ({'project_uuid': self.second}, {'source': '/other'}, {'display_name': ' \n'},
                           {'objective': '\t'}, {'objective': '\ud800'}, {'labels': ['bad label']},
                           {'labels': ['same', 'SAME']}, {'labels': [f'label-{n}' for n in range(33)]},
                           {'operation_id': 'not-uuid'}, {'operation_id': '00000000-0000-1000-8000-000000000000'}):
                args = self.capture_args(**change)
                with self.subTest(change=change), self.assertRaises(Refusal):
                    authority.capture_work(owner, **args)
                self.assertIsNone(authority.operation_result(args['operation_id']))
            with self.assertRaisesRegex(Refusal, 'incompatible'):
                authority.capture_work(replace(owner, sources=(self.source, '/other')),
                                       **self.capture_args(source='/other'))
            self.assertEqual(authority.works_with_labels(), [])
        self.assertFalse(hasattr(Session, 'capture_work'))
        with Authority.open_readonly(self.places['authority_store']) as authority:
            with self.assertRaises(Refusal):
                authority.capture_work(owner, **self.capture_args())

    def test_capture_failure_rolls_back_work_labels_and_nested_receipt(self):
        owner = self.capture_setup()
        args = self.capture_args()
        original = store_module.Store.run
        def fail_capture(store, sql, *parameters):
            if sql.startswith('INSERT INTO work_capture'):
                raise RuntimeError('injected failure after Work creation')
            return original(store, sql, *parameters)
        with Authority.open(self.places['authority_store']) as authority:
            with mock.patch.object(store_module.Store, 'run', fail_capture):
                with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                    authority.capture_work(owner, **args)
            self.assertEqual(authority.works_with_labels(), [])
            self.assertIsNone(authority.operation_result(args['operation_id']))
            self.assertIsNone(authority.operation_result(args['operation_id'] + ':work'))
        with Authority.open(self.places['authority_store']) as authority:
            receipt = authority.capture_work(owner, **args)
            self.assertEqual(authority.work_capture(receipt['work_id']), receipt)
            self.assertEqual(len(authority.work_label_events(receipt['work_id'])), 2)

    def test_capture_preserves_ordinary_and_historical_receipts(self):
        from baton_v12.authority import V12
        owner = self.capture_setup()
        with Authority.open(self.places['authority_store']) as authority:
            direct = authority.create_work('0123abcd-W7', 'impl', operation_id='direct')
            args = dict(instance_id=self.source, project_uuid=self.first, source=self.source, job_id=str(uuid4()),
                        work_id='0123abcd-W8', request_digest='sha256:original', route='impl',
                        contract=V12, labels=[], operation_id='ordinary')
            bound = authority.create_project_work(owner, **args)
            capture_args = self.capture_args()
            captured = authority.capture_work(owner, **capture_args)
            authority.rename_project(owner, self.first, 'New name', operation_id='rename-after-capture')
        with Authority.open(self.places['authority_store']) as authority:
            self.assertEqual(authority.create_project_work(owner, **args), bound)
            self.assertEqual(authority.work_project(args['work_id']), bound)
            self.assertEqual(authority.operation_result('direct'), direct)
            self.assertIsNone(authority.work_capture('0123abcd-W7'))
            self.assertIsNone(authority.work_project('0123abcd-W7'))
            self.assertEqual(authority.capture_work(owner, **capture_args), captured)
            self.assertEqual(authority.work_capture(captured['work_id']), captured)
            # Committed replay may survive source withdrawal; new effects may not.
            from dataclasses import replace
            withdrawn = replace(owner, sources=())
            self.assertEqual(authority.capture_work(withdrawn, **capture_args), captured)
            with self.assertRaises(Refusal):
                authority.capture_work(withdrawn, **self.capture_args())

    def test_capture_does_not_adopt_an_existing_work_or_creation_operation(self):
        from uuid import UUID
        from baton_v12.authority import V12
        owner = self.capture_setup()
        args = self.capture_args()
        work_id = f"{self.authority_uuid[:8]}-W{UUID(args['operation_id']).int}"
        with Authority.open(self.places['authority_store']) as authority:
            original = authority.create_work(work_id, 'parked', contract=V12, phase='parked',
                                             labels=args['labels'], operation_id=args['operation_id'] + ':work')
            with self.assertRaisesRegex(Refusal, 'cannot adopt'):
                authority.capture_work(owner, **args)
            self.assertEqual(authority.project_work(work_id), original)
            self.assertIsNone(authority.work_capture(work_id))
            self.assertIsNone(authority.work_project(work_id))
            self.assertIsNone(authority.operation_result(args['operation_id']))
