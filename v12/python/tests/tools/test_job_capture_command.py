"""Job 015: parked `job create` (one, or many with --from) and `job revise`.

Real Authority, Run and control stores of a connected fixture instance; no
provider, Docker or live call. Nomination runs through the owning start-work
parser exactly as `job schedule J` dispatches it.
"""
import contextlib
import io
import json
import unittest
from pathlib import Path
from uuid import UUID, uuid4

from baton_v12.authority import Authority, Refusal, objective_revision
from unittest import mock

from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import creation, creation_requests, reading, submission, work_views
from tools.creation_ports import ProjectAdmission
from tools import command_errors, disposition_command, job_capture_command, work_command
from tests.tools import test_connected_creation, test_parked_work_nomination

OWNER = 'baton.slaw'


def request_id():
    # The Work ID is the request id's decimal digits; '00' in them can spell a
    # sibling's compact display ID in a substring search (test_parked_work_nomination).
    while True:
        value = str(uuid4())
        if '00' not in str(UUID(value).int):
            return value


class ParkedCreateAndRevise(test_connected_creation.ConnectedCreationCase):
    capture_pair = test_parked_work_nomination.NominationCase.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    start = test_parked_work_nomination.NominationCase.start

    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.capture_pair()

    def run_command(self, main, argv, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err):
            code = main(['--instance', self.selector, *argv], stream=out)
        self.assertEqual(code, expected, err.getvalue())
        return out.getvalue(), err.getvalue()

    def create(self, *argv, expected=0):
        return self.run_command(job_capture_command.create_main, ['--project', self.creation_project, *argv], expected)

    def revise(self, work, *argv):
        out, _ = self.run_command(job_capture_command.revise_main, ['--work', work, '--json', *argv])
        return json.loads(out)

    def works(self):
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            return set(authority.works_with_labels())

    def runs(self):
        store, _ = self.rows()
        return submission.job_rows(store)

    def capture(self, work):
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            return authority.work_capture(work), authority.work_objective_history(work), authority.project_work(work)

    # -- create ---------------------------------------------------------------

    def test_create_records_one_parked_job_and_prints_both_ids(self):
        before, runs = self.works(), self.runs()
        request = request_id()
        out, _ = self.create('--title', 'Brainstorm one', '--objective', 'Try the first idea', '--label', 'idea',
                             '--request-id', request)
        created = self.works() - before
        self.assertEqual(len(created), 1)
        work = created.pop()
        receipt, history, row = self.capture(work)
        self.assertEqual((row['status'], row['phase']), ('open', 'parked'))
        self.assertEqual((receipt['display_name'], receipt['objective'], receipt['labels'], receipt['objective_revision']),
                         ('Brainstorm one', 'Try the first idea', ['idea'], 1))
        self.assertEqual(self.runs(), runs, 'a parked Job has no Run')
        self.assertTrue(out.startswith('created parked Job ' + receipt['display_id'] + ' (' + work + '): Brainstorm one'), out)
        self.assertIn('`' + job_capture_command.STEPS['schedule'].format(job=receipt['display_id'], instance=self.selector) + '`', out)
        self.assertEqual([entry['revision'] for entry in history], [1])

    def test_exact_replay_returns_the_same_job_and_changed_arguments_refuse(self):
        request = request_id()
        operands = ('--title', 'Replay me', '--objective', 'Same text', '--request-id', request)
        first, _ = self.create(*operands, '--json')
        before = self.works()
        again, _ = self.create(*operands, '--json')
        self.assertEqual(json.loads(again), json.loads(first))
        self.assertEqual(self.works(), before)
        text, _ = self.create(*operands)
        self.assertTrue(text.startswith('replayed parked Job '), text)
        for changed in (('--title', 'Other title'), ('--objective', 'Other text')):
            with self.subTest(changed=changed):
                argv = list(operands)
                argv[argv.index(changed[0]) + 1] = changed[1]
                with self.assertRaisesRegex(Refusal, 'reused for different operands'):
                    self.create(*argv)
                self.assertEqual(self.works(), before)

    def test_create_and_revise_record_the_owner_tier_and_the_task_kind(self):
        """05C (SCH-3c): `--tier` is the owner's starting tier (it wins over a
        design's), `--fit` the reserved task kind; both are journalled for the
        Job and revised only while it is parked."""
        from baton_v12.job_manager import cost_tier
        created, _ = self.create('--title', 'Tiered', '--objective', 'Start strong', '--tier', '3', '--fit', 'tui-column',
                                 '--request-id', request_id(), '--json')
        receipt = json.loads(created)
        self.assertEqual((receipt['tier'], receipt['fit']), (3, 'tui-column'))
        store, _ = self.rows()
        self.assertEqual(cost_tier.owner_tier(store, receipt['work_id'])['tier'], 3)
        self.assertEqual(cost_tier.fit_of(store, receipt['work_id']), 'tui-column')
        revised = self.revise(receipt['work_id'], '--tier', '2', '--fit', 'docs', '--request-id', request_id())
        self.assertEqual((revised['tier'], revised['fit']), (2, 'docs'))
        store, _ = self.rows()
        self.assertEqual(cost_tier.owner_tier(store, receipt['work_id'])['tier'], 2)
        self.assertEqual(cost_tier.fit_of(store, receipt['work_id']), 'docs')
        text, _ = self.run_command(job_capture_command.revise_main, ['--work', receipt['work_id'], '--tier', '1',
                                                                     '--request-id', request_id()])
        self.assertIn('starting cost tier 1', text)
        for argv, said in ((('--tier', '9'), 'name a tier from 1 to 4'), (('--fit', 'Bad Kind'), '--fit tui-column')):
            with self.subTest(argv=argv):
                with self.assertRaisesRegex(command_errors.CommandRefusal, said):
                    self.create('--title', 'T', '--objective', 'O', '--request-id', request_id(), *argv)

    def test_create_refuses_without_request_id_or_an_ambiguous_project(self):
        with self.assertRaisesRegex(command_errors.CommandRefusal, '--request-id'):
            self.create('--title', 'T', '--objective', 'O')
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'fresh UUID you generate'):
            self.create('--title', 'T', '--objective', 'O', '--request-id', 'not-a-uuid')
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            several = len(authority.catalog_projects()) > 1
        if several:
            before = self.works()
            with self.assertRaisesRegex(Refusal, 'name one with --project'):
                self.run_command(job_capture_command.create_main, ['--title', 'T', '--objective', 'O', '--request-id', request_id()])
            self.assertEqual(self.works(), before)
        with self.assertRaisesRegex(Refusal, 'is not a registered project'):
            self.run_command(job_capture_command.create_main, ['--project', str(uuid4()), '--title', 'T',
                                                               '--objective', 'O', '--request-id', request_id()])

    def test_request_id_help_is_the_ruled_text(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            job_capture_command.create_main(['--help'])
        self.assertIn(' '.join(command_errors.REQUEST_ID_HELP.split()), ' '.join(out.getvalue().split()))
        # Ruling 035: the retired spellings refuse on both verbs.
        for retired in ('--operation', '--operation-id', '--request'):
            with self.subTest(retired=retired), self.assertRaises((SystemExit, command_errors.CommandRefusal)):
                with contextlib.redirect_stderr(io.StringIO()):
                    job_capture_command.create_main(['--instance', self.selector, '--title', 'T', '--objective', 'O', retired, request_id()])
            with self.subTest(retired=retired, verb='revise'), self.assertRaises((SystemExit, command_errors.CommandRefusal)):
                with contextlib.redirect_stderr(io.StringIO()):
                    job_capture_command.revise_main(['--instance', self.selector, '--work', self.captures[0]['work_id'], '--title', 'T', retired, request_id()])

    # -- create --from FILE -------------------------------------------------

    def test_from_file_records_each_job_with_its_own_result_and_rerun_replays(self):
        conflicted = request_id()
        self.create('--title', 'Taken', '--objective', 'Already recorded', '--request-id', conflicted)
        ids = [request_id(), request_id()]
        blocks = Path(self.root, 'jobs.txt')
        blocks.write_text('title: First idea\nrequest-id: ' + ids[0] + '\nproject: ' + self.creation_project
                          + '\nlabels: idea, cli\n\nObjective line one.\n\nParagraph two.\n---\n'
                          'title: Clashing\nrequest-id: ' + conflicted + '\nproject: ' + self.creation_project
                          + '\n\nDifferent text under a used id\n---\n'
                          'title: Second idea\nrequest-id: ' + ids[1] + '\nproject: ' + self.creation_project
                          + '\nlabel: idea\n\nSecond objective\n')
        before, runs = self.works(), self.runs()
        out, err = self.run_command(job_capture_command.create_main, ['--from', str(blocks)], expected=1)
        lines = out.splitlines()
        self.assertEqual([line.split(' ')[0] for line in lines], ['created', 'refused', 'created'], out)
        self.assertIn(conflicted, lines[1])
        self.assertIn('1 of 3 Jobs refused', err)
        created = self.works() - before
        self.assertEqual(len(created), 2)
        receipts = {self.capture(work)[0]['display_name']: self.capture(work)[0] for work in created}
        self.assertEqual(receipts['First idea']['objective'], 'Objective line one.\n\nParagraph two.')
        self.assertEqual(receipts['First idea']['labels'], ['cli', 'idea'])
        self.assertEqual(self.runs(), runs)
        out, _ = self.run_command(job_capture_command.create_main, ['--from', str(blocks)], expected=1)
        self.assertEqual([line.split(' ')[0] for line in out.splitlines()], ['replayed', 'refused', 'replayed'])
        self.assertEqual(self.works() - before, created)
        document = Path(self.root, 'jobs.json')
        document.write_text(json.dumps({'jobs': [dict(title='JSON idea', objective='From JSON', request_id=request_id(),
                                                      project=self.creation_project)]}))
        out, _ = self.run_command(job_capture_command.create_main, ['--from', str(document), '--json'])
        self.assertEqual([result['state'] for result in json.loads(out)], ['created'])

    def test_a_malformed_file_records_nothing(self):
        shared = request_id()
        cases = {'duplicate.txt': 'title: A\nrequest-id: ' + shared + '\n\nO\n---\ntitle: B\nrequest-id: ' + shared + '\n\nO\n',
                 'blank.txt': 'title: A\nrequest-id: ' + request_id() + '\n\n   \n',
                 'header.txt': 'title: A\nrequest-id: ' + request_id() + '\nobjective is here\n',
                 'bad.json': '[{"title": "A", "objective": "O", "request_id": "nope"}]',
                 'extra.json': json.dumps([dict(title='A', objective='O', request_id=request_id(), owner='x')])}
        before = self.works()
        for name, text in cases.items():
            with self.subTest(name=name):
                path = Path(self.root, name)
                path.write_text('title: Fine\nrequest-id: ' + request_id() + '\n\nFine\n---\n' + text if name.endswith('.txt') else text)
                with self.assertRaises(job_capture_command.FileRefusal):
                    self.run_command(job_capture_command.create_main, ['--from', str(path)])
                self.assertEqual(self.works(), before)
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'drop --title'):
            self.run_command(job_capture_command.create_main, ['--from', str(path), '--title', 'T'])

    # -- revise -------------------------------------------------------------

    def test_revise_appends_history_every_reader_shows_current_text_and_replays(self):
        work = self.captures[1]['work_id']
        original = self.captures[1]
        request = request_id()
        receipt = self.revise(work, '--objective', 'Sharper objective', '--request-id', request)
        self.assertEqual((receipt['revision'], receipt['display_name'], receipt['objective'], receipt['changed']),
                         (2, 'B', 'Sharper objective', ['objective']))
        self.assertEqual(self.revise(original['display_id'], '--objective', 'Sharper objective', '--request-id', request), receipt)
        with self.assertRaisesRegex(Refusal, 'reused for different operands'):
            self.revise(work, '--objective', 'Something else', '--request-id', request)
        renamed = self.revise(original['display_id'], '--title', 'B renamed', '--request-id', request_id())
        self.assertEqual((renamed['revision'], renamed['display_name'], renamed['objective']), (3, 'B renamed', 'Sharper objective'))
        current, history, row = self.capture(work)
        self.assertEqual(current, dict(original, display_name='B renamed', objective='Sharper objective', objective_revision=3))
        self.assertEqual([(entry['revision'], entry['display_name'], entry['objective']) for entry in history],
                         [(1, 'B', original['objective']), (2, 'B', 'Sharper objective'), (3, 'B renamed', 'Sharper objective')])
        self.assertEqual(row['phase'], 'parked')
        with self.assertRaisesRegex(Refusal, 'nothing to revise'):
            self.revise(work, '--title', 'B renamed', '--request-id', request_id())
        # `job status J` (work show): current capture plus the full history.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(work_command.main(['show', '--instance', self.selector, '--work', original['display_id']]), 0)
        shown = json.loads(out.getvalue())
        self.assertEqual(shown['capture']['objective'], 'Sharper objective')
        self.assertEqual([entry['revision'] for entry in shown['objective_history']], [1, 2, 3])
        # The status/TUI read model shows the current text and revision.
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                       incarnation='observer', clock=lambda: '2026-12-15T00:00:00.000Z',
                                       authority_store=self.owned['authority_store'])
        found = next(one for one in work_views.backlog(document) if one['work_id'] == work)
        self.assertEqual((found['display_name'], found['objective'], found['objective_revision']), ('B renamed', 'Sharper objective', 3))
        self.assertIn('Objective: Sharper objective', work_views.view(document, found)['details'])
        # The untouched sibling keeps its capture bytes exactly.
        self.assertEqual(self.capture(self.captures[0]['work_id'])[0], self.captures[0])

    def test_a_revised_parked_jobs_row_shows_the_revised_name(self):
        # 04R: a Job row shows the Job's CURRENT captured name; after `job
        # revise` changes the title, the parked Job's row says the new one.
        from tools import job_tui, job_viewer
        work = self.captures[1]['work_id']
        self.revise(work, '--title', 'B renamed', '--request-id', request_id())
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                       incarnation='observer', clock=lambda: '2026-12-15T00:00:00.000Z',
                                       authority_store=self.owned['authority_store'])
        found = next(one for one in work_views.backlog(document) if one['work_id'] == work)
        self.assertEqual(work_views.view(document, found)['job_name'], 'B renamed')
        view = job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True))
        rows = [(seen, job_tui._row_name(seen, record)) for _, seen, record in view.jobs if (record.get('work_id') or seen.get('work_id')) == work]
        self.assertEqual([(seen['job_name'], row) for seen, row in rows], [('B renamed', 'B renamed')])

    def test_nomination_binds_the_current_revision_and_revise_then_refuses(self):
        work = self.captures[1]['work_id']
        self.revise(work, '--objective', 'Revised before scheduling', '--request-id', request_id())
        receipt = self.start()
        self.assertEqual(receipt['job_id'], self.job)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selection = authority.work_selection(work)['selection']
        self.assertEqual((selection['objective_revision'], selection['objective']), (2, 'Revised before scheduling'))
        with self.assertRaisesRegex(Refusal, 'nominated Run executing objective revision 2, and a Job is revised only while parked'
                                    '.*run thread ruling ' + self.job + ' --instance INSTANCE.*job create.*job close'):
            self.revise(work, '--objective', 'Too late', '--request-id', request_id())
        self.assertEqual(self.capture(work)[0]['objective'], 'Revised before scheduling')
        self.assertEqual(self.start(), receipt, 'exact schedule replay keeps the original Run')

    def test_a_revise_between_composing_and_reserving_leaves_no_run_and_names_a_new_request(self):
        """Review 2026-12-15: the request is composed on revision 1, the
        revision lands before the Authority reservation, and the schedule is
        refused there. No Run, no pending creation, no selection; an exact
        retry stays refused with the same exit; a NEW request binds revision 2."""
        work, display = self.captures[1]['work_id'], self.captures[1]['display_id']
        original = ProjectAdmission.bind

        def racing(port, operands):
            self.revise(work, '--objective', 'Raced in', '--request-id', request_id())
            return original(port, operands)
        with mock.patch.object(ProjectAdmission, 'bind', racing), self.assertRaises(ContractRefusal) as refused:
            self.start()
        said = str(refused.exception)
        for needed in ('Job ' + display + ' was revised after this schedule request was composed',
                       'binds objective revision 1, the Job is at revision 2',
                       '`baton-v12-stack job status ' + display + ' --instance INSTANCE`',
                       objective_revision.step('schedule', job=display),
                       'a NEW request id (--run-id and --request-file)'):
            self.assertIn(needed, said)
        store, _ = self.rows()

        def nothing_left():
            self.assertEqual(submission.job_rows(store), [], 'no Run: no job or stage row')
            self.assertEqual(creation_requests.pending(store), [], 'no pending creation for the scheduler to serve')
            self.assertFalse(creation_requests.has_pending(store))
            self.assertEqual(creation_requests.status(store, self.job)['state'], 'refused')
            # The Run id is spent: its inert reservation (CUT A) stays, as for
            # every refusal at the Authority binding, so the same id can never
            # name another request. It is no Run and nothing resumes it.
            self.assertEqual(creation.created_job_of(store, self.job)['state'], 'intended')
            with Authority.open_readonly(self.owned['authority_store']) as authority:
                self.assertIsNone(authority.work_selection(work))
                self.assertEqual(authority.project_work(work)['phase'], 'parked')
            document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                           incarnation='observer', clock=lambda: '2026-12-15T00:00:00.000Z',
                                           authority_store=self.owned['authority_store'])
            self.assertEqual(document['jobs'], [])
        nothing_left()
        # Retrying the same request is refused again, before any effect: the
        # retained request holds revision 1 and the client now composes
        # revision 2, so the retained-request check names the same exit.
        with self.assertRaisesRegex(ContractRefusal, 'a new UUID and request file'):
            self.start()
        nothing_left()
        # A NEW request (Run id and request file) binds the current revision.
        self.job = str(uuid4())
        receipt = self.start(job_id=self.job, request_file=str(Path(self.root, 'fresh.json')))
        self.assertEqual(receipt['job_id'], self.job)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selection = authority.work_selection(work)['selection']
        self.assertEqual((selection['objective_revision'], selection['objective']), (2, 'Raced in'))

    def test_revise_refuses_on_a_closed_job_naming_the_fix(self):
        work = self.captures[0]['work_id']
        with Authority.open(self.owned['authority_store']) as authority:
            authority.grant_capability(OWNER, 'close', scope=authority.project_work(work)['scope'])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(disposition_command.main(['satisfied-elsewhere', '--authority-store', self.owned['authority_store'],
                '--authority-uuid', self.owned['authority_uuid'], '--participant', OWNER, '--work', work,
                '--request-id', 'closed-015', '--rationale', 'Delivered elsewhere',
                '--evidence-kind', 'work', '--evidence-reference', self.captures[1]['work_id']]), 0)
        with self.assertRaisesRegex(Refusal, 'is closed; a terminal Job keeps its text.*job create --title'):
            self.revise(work, '--objective', 'After closing', '--request-id', request_id())
        self.assertEqual(self.capture(work)[1][-1]['revision'], 1)

    def test_revise_refuses_without_text_or_request_id(self):
        work = self.captures[0]['work_id']
        with self.assertRaisesRegex(command_errors.CommandRefusal, '--title, --objective, --tier or --fit'):
            self.revise(work, '--request-id', request_id())
        with self.assertRaisesRegex(command_errors.CommandRefusal, 'fresh UUID you generate'):
            self.revise(work, '--title', 'X')
        with self.assertRaisesRegex(Refusal, 'nonblank'):
            self.revise(work, '--objective', '  ', '--request-id', request_id())


class TheInstalledCommand(test_connected_creation.ConnectedCreationCase):
    """The 015 CLI cutover: parked `job create` and `job revise J` through the
    installed router (`baton-v12-stack job ...`), end to end with `job schedule J`."""

    capture_pair = ParkedCreateAndRevise.capture_pair

    def setUp(self):
        test_connected_creation.ConnectedCreationCase.setUp(self)
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.capture_pair()
    works = ParkedCreateAndRevise.works
    runs = ParkedCreateAndRevise.runs
    capture = ParkedCreateAndRevise.capture

    def stack(self, *argv, expected=0):
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(list(argv))
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        return out.getvalue(), err.getvalue()

    def installed_create(self, title, objective, *argv):
        before = self.works()
        out, _ = self.stack('job', 'create', '--instance', self.selector, '--project', self.creation_project,
                            '--title', title, '--objective', objective, '--request-id', request_id(), '--json', *argv)
        receipt = json.loads(out)
        self.assertEqual(self.works() - before, {receipt['work_id']})
        return receipt

    def test_parked_create_and_revise_through_the_installed_router(self):
        runs = self.runs()
        receipt = self.installed_create('Quick idea', 'First text', '--label', 'idea')
        work, shown = receipt['work_id'], receipt['display_id']
        captured, history, row = self.capture(work)
        self.assertEqual((row['phase'], captured['labels'], captured['objective_revision']), ('parked', ['idea'], 1))
        self.assertEqual(self.runs(), runs, 'a parked Job has no Run')
        out, _ = self.stack('job', 'revise', shown, '--instance', self.selector, '--objective', 'Sharper text',
                            '--request-id', request_id())
        self.assertTrue(out.startswith('revised Job ' + shown + ' (' + work + ') to revision 2: Quick idea'), out)
        captured, history, _ = self.capture(work)
        self.assertEqual((captured['objective'], captured['objective_revision']), ('Sharper text', 2))
        self.assertEqual([(one['revision'], one['objective']) for one in history], [(1, 'First text'), (2, 'Sharper text')])
        # `job status J` shows the whole history.
        out, _ = self.stack('job', 'status', shown, '--instance', self.selector)
        self.assertEqual([one['objective'] for one in json.loads(out)['objective_history']], ['First text', 'Sharper text'])
        # A Run identity is never a Job: J only.
        self.stack('job', 'revise', '--instance', self.selector, '--objective', 'x', '--request-id', request_id(), expected=2)

    def test_the_installed_help_lists_both_forms(self):
        out, _ = self.stack('job', '--help')
        self.assertIn('revise', out)
        self.assertIn('parked Job', out)
        out, _ = self.stack('job', 'create', '--help')
        for text in ('Parked Job', '--title', '--objective', '--from', '--schedule', '--mode'):
            self.assertIn(text, out)
        out, _ = self.stack('job', 'revise', '--help')
        for text in ('J', '--title', '--objective', '--request-id'):
            self.assertIn(text, out)
        self.assertNotIn('--work', out)

    def test_create_revise_then_schedule_binds_the_revision_and_revise_then_refuses(self):
        receipt = self.installed_create('Scheduled later', 'Rough text')
        work, shown = receipt['work_id'], receipt['display_id']
        self.stack('job', 'revise', shown, '--instance', self.selector, '--title', 'Scheduled now',
                   '--objective', 'Final text', '--request-id', request_id())
        out, _ = self.stack('job', 'schedule', shown, '--instance', self.selector, '--task', 'Scheduled now',
                            '--run-id', self.job, '--request-file', self.request_file, '--source-commit',
                            self.nomination_commit, '--job-scope', 'v12', '--acceptance', 'Independently reviewed')
        self.assertEqual(json.loads(out)['job_id'], self.job)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selection = authority.work_selection(work)['selection']
        self.assertEqual((selection['objective_revision'], selection['objective']), (2, 'Final text'))
        # A scheduled Job is not revised; the refusal names the exits.
        _, err = self.stack('job', 'revise', shown, '--instance', self.selector, '--objective', 'Too late',
                            '--request-id', request_id(), expected=1)
        said = ' '.join(err.split())
        self.assertIn('a Job is revised only while parked', said)
        self.assertIn('run thread ruling ' + self.job, said)
        self.assertIn('job create', said)
        self.assertIn('job close ' + shown, said)
        self.assertEqual(self.capture(work)[0]['objective'], 'Final text')

    def test_a_parked_create_needs_no_worker_and_scheduling_checks_the_role(self):
        from tools.creation_ports import BindingRefusal
        receipt = self.installed_create('No pool yet', 'Captured before any worker')
        self.assertEqual(self.capture(receipt['work_id'])[2]['phase'], 'parked')
        # The role check is scheduling's (owner ruling, 015 cutover).
        held = {"workers": []}
        from tools import creation_ports
        with mock.patch.object(creation_ports.DeploymentDerivation, 'held', return_value=held, create=True):
            out, err = io.StringIO(), io.StringIO()
            from tools import stack_command
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = stack_command.cli(['job', 'schedule', receipt['display_id'], '--instance', self.selector,
                                           '--task', 'No pool yet', '--run-id', self.job, '--request-file',
                                           self.request_file, '--source-commit', self.nomination_commit,
                                           '--job-scope', 'v12', '--acceptance', 'Reviewed'])
        self.assertNotEqual(code, 0)
        self.assertIn('pool add-worker', err.getvalue() + out.getvalue())
        self.assertIn('before scheduling a Run that owes that stage', ' '.join((err.getvalue() + out.getvalue()).split()))


class EveryNamedCommandParses(unittest.TestCase):
    """Review 2026-12-15 (round 3): every command a refusal or hint of this Job
    names parses with its operands. The docs test does not read Python strings."""

    SAMPLE = dict(job='0AB', run='20000000-0000-4000-8000-000000000009', instance='INSTANCE')

    def parses(self, command):
        from tests.tools import test_terminal_job_archive
        test_terminal_job_archive.RefusalCommandsParse('test_every_named_command_parses_through_the_release_router').parses(command)

    def test_every_installed_step_parses_under_the_installed_router(self):
        named = [(objective_revision, key) for key in objective_revision.STEPS] + [(objective_revision, 'close')]
        named += [(job_capture_command, key) for key in job_capture_command.STEPS]
        for module, key in named:
            command = (objective_revision.step(key, **self.SAMPLE).strip('`') if module is objective_revision
                       else module.STEPS[key].format(**self.SAMPLE))
            with self.subTest(step=key, command=command):
                self.parses(command)

    def test_no_refusal_text_names_a_command_outside_steps(self):
        import ast, re
        for module in (objective_revision, job_capture_command):
            tree = ast.parse(Path(module.__file__).read_text())
            steps = next(node for node in tree.body if isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == 'STEPS')
            inside = {id(node) for node in ast.walk(steps)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
                    with self.subTest(module=module.__name__, text=node.value[:60]):
                        self.assertIsNone(re.search(r'`baton-v12-stack\b|--operation\b|--operation-id\b', node.value))
