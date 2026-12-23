"""Joined nomination evidence with real stores and deterministic runtime fixtures.

No live provider or Docker calls. Capture receipts come from Authority; faults
interrupt real owner operations rather than inventing successful receipts.
"""
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority, Refusal
from baton_v12.contracts import ContractRefusal
from baton_v12.job_manager import creation, submission
from baton_v12.worker_manager import ControlStore
from tools import instance, job_manager, project_catalog, work_command
from tools.creation_ports import ProjectAdmission
from tests.tools import test_connected_creation

# The Work ID is the capture operation UUID's 39 decimal digits, and TUI search
# matches substrings anywhere in it. Digits holding '00' can spell a sibling's
# compact display ID ('000', '001', ...), so a random operation id makes a
# display-id search land on the wrong Work about one run in thirty. These two
# constants have no '00' anywhere in their decimal expansion.
CAPTURE_OPERATIONS = {'A': 'fe1b1434-3b10-4980-950c-aef9618a9261',
                      'B': '62b8a158-e9f0-4cf8-a6e9-d6a12a8161e5'}


def head(repository):
    """The commit `repository`'s HEAD names."""
    return subprocess.run(['git', '-C', repository, 'rev-parse', 'HEAD'], check=True, capture_output=True, text=True).stdout.strip()


def commit(repository, message):
    """THE fixture commit: one empty commit in `repository` by the fixture author; returns it."""
    subprocess.run(['git', '-C', repository, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '--allow-empty', '-m', message], check=True, capture_output=True)
    return head(repository)


class NominationCase(test_connected_creation.ConnectedCreationCase):
    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        self.capture_pair()

    def capture_pair(self):
        self.selector = instance.layout(self.state)['instance']
        self.owner = project_catalog._authenticate(instance.read(self.selector), self.selector)
        self.source = next(w['deployment']['nominated_source'] for w in self.configuration()['workers'] if w['role'] == 'implementation')
        # Private registered source: nomination now authenticates a real object.
        if not Path(self.source, '.git').exists():
            for args in (['init'], ['config', 'user.name', 'Fixture'], ['config', 'user.email', 'fixture@example.invalid']):
                subprocess.run(['git', '-C', self.source, *args], check=True, capture_output=True)
            self.nomination_commit = commit(self.source, 'nomination base')
        else:
            self.nomination_commit = head(self.source)
        with Authority.open(self.owned['authority_store']) as authority:
            self.captures = [authority.capture_work(self.owner, project_uuid=self.creation_project,
                source=self.source, display_name=name, objective='Implement objective ' + name,
                labels=['backlog'], operation_id=CAPTURE_OPERATIONS[name]) for name in ('A', 'B')]
        self.job = str(uuid4())
        self.request_file = str(Path(self.root, 'nomination.json'))

    def start_argv(self, **changes):
        options = dict(work=self.captures[1]['work_id'], task='Selected B', job_id=self.job,
                       request_file=self.request_file, source_commit=self.nomination_commit, work_scope='v12', acceptance='Original Work is independently reviewed',
                       template='implementation-review/1')  # 07U: a scheduled Run names its template
        options.update(changes)
        argv = ['start-work', '--instance', self.selector]
        for key, value in options.items():
            if value is None:
                continue
            argv += ['--' + key.replace('_', '-'), str(value)]
        return argv

    def start(self, **changes):
        out = io.StringIO()
        self.assertEqual(job_manager.main(self.start_argv(**changes), stream=out), 0)
        return json.loads(out.getvalue())

    def parked(self, index):
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            capture = self.captures[index]
            self.assertEqual(authority.work_capture(capture['work_id']), capture)
            self.assertEqual(authority.work_project(capture['work_id']), capture)
            self.assertEqual(authority.project_work(capture['work_id'])['phase'], 'parked')
            self.assertIsNone(authority.work_selection(capture['work_id']))

    def test_invalid_or_omitted_commit_refuses_before_reservation(self):
        store, _ = self.rows()
        blob = subprocess.run(['git', '-C', self.source, 'hash-object', '-w', '--stdin'],
            input='not a commit', check=True, capture_output=True, text=True).stdout.strip()
        # A ref whose name looks like an object ID is still not that object.
        subprocess.run(['git', '-C', self.source, 'branch', '1' * 40], check=True, capture_output=True)
        for commit in (None, '', 'HEAD', 'main', self.nomination_commit[:12], '0' * 40, '1' * 40, blob):
            with self.subTest(commit=commit):
                path = str(Path(self.root, 'invalid-' + str(uuid4()) + '.json'))
                with self.assertRaises(ContractRefusal):
                    self.start(source_commit=commit, request_file=path)
                self.assertEqual(submission.job_rows(store), [])
                self.assertIsNone(creation.resolution_of(store, self.job))
                self.parked(1)

    def test_commit_in_another_source_cannot_satisfy_nomination(self):
        foreign = Path(self.root, 'foreign')
        subprocess.run(['git', 'init', str(foreign)], check=True, capture_output=True)
        made = commit(str(foreign), 'foreign')
        with self.assertRaisesRegex(ContractRefusal, 'unavailable'):
            self.start(source_commit=made)
        store, _ = self.rows()
        self.assertIsNone(creation.resolution_of(store, self.job))
        self.parked(1)

    def test_changed_commit_refuses_but_exact_retry_keeps_original(self):
        receipt = self.start()
        other = commit(self.source, 'later')
        self.assertNotEqual(other, self.nomination_commit)
        with self.assertRaises(ContractRefusal):
            self.start(source_commit=other)
        # A fresh local request file cannot bypass the durable intent check.
        with self.assertRaises(ContractRefusal):
            self.start(source_commit=other, request_file=str(Path(self.root, 'changed.json')))
        with mock.patch.object(ProjectAdmission, 'nomination_source', side_effect=AssertionError('exact replay must use retained source')):
            self.assertEqual(self.start(), receipt)
        self.assertEqual(receipt['binding']['project_source']['revision'], self.nomination_commit)

    def test_selected_identity_and_ordinary_creation_and_capture_controls(self):
        self.parked(0)
        self.parked(1)
        store, _ = self.rows()
        self.assertEqual(submission.job_rows(store), [])
        receipt = self.start()
        self.assertEqual(receipt, self.start())
        self.assertEqual(receipt['work_id'], self.captures[1]['work_id'])
        self.assertEqual(creation.job_work_of(store, self.job), receipt['work_id'])
        self.assertEqual(receipt['project_binding']['project_uuid'], self.creation_project)
        self.assertEqual({s['work_id'] for s in submission.stages_of(store, self.job)}, {receipt['work_id']})
        self.parked(0)
        with Authority.open(self.owned['authority_store']) as authority:
            capture = self.captures[0]
            self.assertEqual(authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                display_name='A', objective='Implement objective A', labels=['backlog'], operation_id=capture['operation_id']), capture)
            with self.assertRaises(Refusal):
                authority.capture_work(self.owner, project_uuid=self.creation_project, source=self.source,
                    display_name='Changed', objective='Implement objective A', labels=['backlog'], operation_id=capture['operation_id'])
        direct = self.answered(task='Direct remains supported')
        self.assertEqual(direct['work_id'], creation.generated_work_id(self.owned['authority_uuid'], direct['job_id']))
        self.assertEqual(direct, self.answered(task='Direct remains supported'))

    def test_selection_cut_restart_replays_original_snapshot_and_receipt(self):
        bind = ProjectAdmission.bind
        def interrupt(port, operands):
            bind(port, operands)
            raise RuntimeError('selection committed; simulated interruption')
        with mock.patch.object(ProjectAdmission, 'bind', interrupt), self.assertRaisesRegex(RuntimeError, 'interruption'):
            self.start()
        store, _ = self.rows()
        self.assertEqual(submission.job_rows(store), [])
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selected = authority.work_selection(self.captures[1]['work_id'])
            self.assertEqual(selected['selection']['job_id'], self.job)
            self.assertIsNone(selected['activation'])
            self.assertEqual(authority.project_work(self.captures[1]['work_id'])['phase'], 'parked')
        with Authority.open(self.owned['authority_store']) as authority:
            with self.assertRaisesRegex(Refusal, 'pending nomination'):
                authority.session('baton.slaw').close(dict(work_id=self.captures[1]['work_id'], operation_id='close-pending', outcome='success',
                    rationale='must not withdraw selection'))
            with self.assertRaisesRegex(Refusal, 'nomination'):
                authority.session('baton.slaw').start_phase(dict(work_id=self.captures[1]['work_id'], operation_id='phase-pending',
                    to_route='impl', expect=None))
        import contextlib
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(work_command.main(['show', '--instance', self.selector, '--work', self.captures[1]['work_id']]), 0)
        shown = json.loads(output.getvalue())
        self.assertEqual(shown['admission'], 'nominated-admission-incomplete')
        self.assertEqual(shown['retained_request']['request']['task']['job_id'], self.job)
        # Generic submission cannot bypass incomplete admission even with its exact document.
        with self.assertRaisesRegex(ContractRefusal, 'incomplete'):
            submission.submit(store, creation.resolution_of(store, self.job)['submission'])
        taken = SimpleNamespace(authority_uuid=self.owned['authority_uuid'], store=self.owned['job_store'], control=self.owned['control_store'])
        with ControlStore.open_readonly(self.owned['control_store'], incarnation='restarted-manager', clock=job_manager._utc_clock()) as control:
            with mock.patch('tools.creation_ports.DeploymentDerivation.derived', side_effect=AssertionError('must reuse retained resolution')):
                self.assertIsNotNone(job_manager._answer_requests(taken, store, control))
        receipt = self.start()
        child = subprocess.run([sys.executable, '-m', 'tools.job_manager', *self.start_argv()],
            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=45)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(child.stdout), receipt)
        self.assertEqual(len(submission.job_rows(store)), 1)
        self.assertEqual(len(submission.submission_rows(store)), 1)
        self.parked(0)

    def test_concurrent_exact_selection_and_conflicting_intent(self):
        children = [subprocess.Popen([sys.executable, '-m', 'tools.job_manager', *self.start_argv()],
            cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        answers = []
        try:
            for child in children:
                out, err = child.communicate(timeout=45)
                self.assertEqual(child.returncode, 0, err)
                answers.append(json.loads(out))
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        self.assertEqual(*answers)
        with self.assertRaises(ContractRefusal):
            self.start(task='Conflicting')
        # 085 (D46): a new Run id for a Job that has a Run is refused before the owning parser, naming the paths.
        with self.assertRaisesRegex(ContractRefusal, 'already has Run ' + answers[0]['job_id']):
            self.start(job_id=str(uuid4()), request_file=str(Path(self.root, 'conflict.json')))
        store, _ = self.rows()
        self.assertEqual(len(submission.job_rows(store)), 1)
        self.assertEqual(len(submission.submission_rows(store)), 1)
        self.parked(0)

    def test_remaining_admission_cuts_preserve_one_selection(self):
        for cut in ('reservation', 'binding', 'activation', 'submission'):
            with self.subTest(cut=cut):
                self.job = str(uuid4())
                self.request_file = str(Path(self.root, cut + '.json'))
                with Authority.open(self.owned['authority_store']) as authority:
                    self.captures[1] = authority.capture_work(self.owner, project_uuid=self.creation_project,
                        source=self.source, display_name=cut, objective='Recover ' + cut,
                        operation_id=str(uuid4()))
                if cut == 'reservation':
                    target, name = creation, '_reserved'
                elif cut == 'binding':
                    target, name = creation, '_bound'
                elif cut == 'activation':
                    target, name = Authority, 'activate_work_job'
                else:
                    target, name = submission, 'submit'
                original = getattr(target, name)
                def interrupt(*args, **kwargs):
                    original(*args, **kwargs)
                    raise RuntimeError('simulated interruption')
                with mock.patch.object(target, name, interrupt), self.assertRaises(RuntimeError):
                    self.start()
                with mock.patch('tools.creation_ports.DeploymentDerivation.derived', side_effect=AssertionError('resolution changed')):
                    receipt = self.start()
                self.assertEqual(receipt, self.start())
                self.assertEqual(receipt['work_id'], self.captures[1]['work_id'])
                store, _ = self.rows()
                self.assertEqual(len(submission.stages_of(store, self.job)), 2)
                with Authority.open_readonly(self.owned['authority_store']) as authority:
                    self.assertEqual(authority.work_selection(receipt['work_id'])['selection'], receipt['project_binding'])
                self.parked(0)

    def test_owner_gate_and_project_override_and_objective_are_preserved(self):
        with mock.patch('tools.manual_job.os.getuid', return_value=os.getuid()+1), self.assertRaises((ContractRefusal, Refusal)):
            self.start()
        with self.assertRaises(ContractRefusal):
            self.start(project=str(uuid4()))
        with self.assertRaises(ContractRefusal):
            self.start(statement='Changed objective')
        self.parked(0)
        self.parked(1)


    # -- 01L S6b: the Job noun over the same owning parser and receipts ------

    def router(self, argv):
        import contextlib
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(argv)
        return code, out.getvalue(), err.getvalue()

    def display(self, work):
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            return authority.work_display_id(work)

    def schedule_argv(self, item, **changes):
        """`job schedule J` with exactly the operands `start_argv` gives `start-work`."""
        old = self.start_argv(**changes)
        at = old.index('--work')
        from tools import cli_renames  # 05A: the installed spelling of each flag
        return cli_renames.flag_user(['job', 'schedule', item] + old[1:at] + old[at + 2:])

    def test_job_schedule_replays_an_old_start_work_receipt_to_its_original_run(self):
        """The receipt is written through the owning parser the old installed
        `manager start-work` dispatched to (job_manager.main), exactly as that
        CLI wrote it; `job schedule J` with the same operands replays it."""
        work = self.captures[1]['work_id']
        receipt = self.start()
        self.assertEqual(receipt['job_id'], self.job)
        store, _ = self.rows()
        before = submission.job_rows(store)
        for item in (self.display(work), work):
            with self.subTest(item=item):
                code, out, err = self.router(self.schedule_argv(item))
                self.assertEqual(code, 0, err)
                self.assertEqual(json.loads(out), receipt)
        self.assertEqual(submission.job_rows(store), before)
        # A different request under the same identities is the owner's refusal.
        code, out, err = self.router(self.schedule_argv(self.display(work), task='Changed task'))
        self.assertNotEqual(code, 0)
        self.assertTrue(err.startswith('refused: '), err)
        self.assertEqual(submission.job_rows(store), before)
        # The old spelling is refused naming the new one with J in place.
        code, out, err = self.router(['manager', *self.start_argv()])
        self.assertEqual((code, out), (2, ''))
        # Job 078: the dispatcher resolves the selector before the rename lookup; the new line names its real path.
        self.assertIn('use `baton-v12-stack job schedule ' + work + ' --instance=' + os.path.realpath(self.selector), err)

    def assert_successor_exits(self, err, display, run):
        """085 (D46): the refusal's exits are argv lines on THIS instance: finish, create the superseding Job, and
        (with a Run) the same-text rerun of the Job's CURRENT Run."""
        self.assertTrue(err.startswith('refused: '), err)
        self.assertIn('supersedes <old id>', err)
        real = os.path.realpath(self.selector)
        lines = [line for line in err.splitlines() if 'baton-v12-stack job ' in line]
        finish = [line for line in lines if ' job finish ' + display + ' ' in line]
        create = [line for line in lines if ' job create ' in line and '(supersedes ' + display + ')' in line]
        self.assertEqual((len(finish), len(create)), (1, 1), err)
        for line in finish + create:
            self.assertTrue('--instance ' + real in line or '--instance ' + self.selector in line, line)
        if run is not None:
            rerun = [line for line in lines if ' job replace-run ' + display + ' ' in line]
            self.assertEqual(len(rerun), 1, err)
            self.assertIn('--expect-run ' + run, rerun[0])

    def test_scheduling_a_job_that_has_a_run_names_the_successor_path(self):
        """085 (owner 2026-12-20, D46): `job schedule` starts only a Job with no Run. A new request for a Job whose
        Run exists is refused before the owning parser, with structured exits on this instance; an exact retry
        (its request file kept) still replays the original receipt."""
        work = self.captures[1]['work_id']
        receipt = self.start()
        display = self.display(work)
        store, _ = self.rows()
        before = submission.job_rows(store)
        self.request_file = str(Path(self.root, 'second-schedule.json'))
        code, out, err = self.router(self.schedule_argv(display, job_id=str(uuid4())))
        self.assertEqual((code, out), (1, ''), err)
        self.assertIn('Job ' + display + ' already has Run ' + receipt['job_id'], err)
        self.assert_successor_exits(err, display, receipt['job_id'])
        self.assertFalse(Path(self.request_file).exists())
        self.assertEqual(submission.job_rows(store), before)
        self.request_file = str(Path(self.root, 'nomination.json'))
        code, out, err = self.router(self.schedule_argv(display))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), receipt)

    def test_the_schedule_refusal_names_the_current_run_not_the_first(self):
        """085 review r1 (10): after a replacement the rerun exit expects the CURRENT selection."""
        from tools import start_work
        first, current = str(uuid4()), str(uuid4())
        runs = dict(history=[dict(job_id=first), dict(job_id=current)], selected_job_id=current)
        check = lambda runs, rest, captured=True: start_work._refuse_a_job_with_runs(
            runs, '0AB', '/i/instance.json', rest, work='W', captured=captured)
        with self.assertRaises(ContractRefusal) as caught:
            check(runs, [])
        rerun = next(one for one in caught.exception.exits if one['label'] == 'rerun')
        self.assertEqual(rerun['command'][rerun['command'].index('--expect-run') + 1], current)
        self.assertEqual(rerun['command'][rerun['command'].index('--instance') + 1], '/i/instance.json')
        self.assertIn('<new-uuid>', rerun['fill'])
        # A retry by a Run id the Job already has passes on to the owning parser -- the EFFECTIVE (last) one, as
        # argparse keeps it (review r2, K).
        self.assertIsNone(check(runs, ['--job-id', first]))
        self.assertIsNone(check(runs, ['--job-id', str(uuid4()), '--job-id', first]))
        with self.assertRaises(ContractRefusal):
            check(runs, ['--job-id', first, '--job-id', str(uuid4())])
        # A Job `job create --schedule` made (no capture) is never a schedule replay (review r2, 5).
        with self.assertRaises(ContractRefusal):
            check(runs, ['--job-id', first], captured=False)
        self.assertIsNone(check(dict(history=[], selected_job_id=None), []))

    def test_scheduling_a_job_create_schedule_job_names_the_successor_path(self):
        """085 review r2 (5, C-b): a Job `job create --schedule` made has a Run and no capture. Scheduling it -- even
        reusing its creation's request file or Run id -- is the D46 refusal, never the generic parked-Job error."""
        request_file = str(Path(self.root, 'direct-create.json'))
        created = self.answered(request_file=request_file)
        work = created['work_id']
        display = self.display(work)
        for changes in (dict(job_id=str(uuid4()), request_file=str(Path(self.root, 'fresh.json'))),
                        dict(job_id=created['job_id'], request_file=str(Path(self.root, 'other.json'))),
                        dict(job_id=None, request_file=request_file)):
            with self.subTest(changes=changes):
                argv = self.schedule_argv(display, **changes)
                code, out, err = self.router(argv)
                self.assertEqual((code, out), (1, ''), err)
                self.assertIn('Job ' + display + ' already has Run ' + created['job_id'], err)
                self.assert_successor_exits(err, display, created['job_id'])

    def test_a_changed_request_on_a_kept_file_names_the_successor_path(self):
        """085 review r3 (5): the Job's own kept request file with a fresh Run id or another source commit is a
        changed request -- `retain_request`'s exact-replay decision says so -- and is refused with the D46 exits; the
        exact retry still replays."""
        work = self.captures[1]['work_id']
        receipt = self.start()
        display = self.display(work)
        store, _ = self.rows()
        before = submission.job_rows(store)
        other = commit(self.source, 'newer base')
        for changes in (dict(job_id=str(uuid4())), dict(source_commit=other)):
            with self.subTest(changes=changes):
                code, out, err = self.router(self.schedule_argv(display, **changes))
                self.assertEqual((code, out), (1, ''), err)
                self.assertIn('Job ' + display + ' already has Run ' + receipt['job_id'], err)
                self.assert_successor_exits(err, display, receipt['job_id'])
        self.assertEqual(submission.job_rows(store), before)
        code, out, err = self.router(self.schedule_argv(display))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), receipt)

    def test_a_request_file_of_another_job_is_no_replay(self):
        """085 review r2 (5): a kept request file exempts only a replay of THIS Job's own schedule."""
        receipt = self.start()
        other = self.captures[0]['work_id']
        display = self.display(other)
        self.request_file = str(Path(self.root, 'first-of-a.json'))
        first = self.start(work=other, job_id=str(uuid4()))
        self.request_file = str(Path(self.root, 'nomination.json'))   # B's own kept request, B's Run
        code, out, err = self.router(self.schedule_argv(display, job_id=None))
        self.assertEqual((code, out), (1, ''), err)
        self.assertIn('Job ' + display + ' already has Run ' + first['job_id'], err)
        self.assertNotEqual(receipt['job_id'], first['job_id'])

    def test_replace_run_with_new_text_names_the_successor_path(self):
        """085 review r1 (7): text, acceptance and source operands are refused naming D46, not by a parser error."""
        work = self.captures[1]['work_id']
        receipt = self.start()
        display = self.display(work)
        for flag, value in (('--objective', 'New text'), ('--acceptance', 'New criterion'),
                            ('--source-commit', 'b' * 40)):
            with self.subTest(flag=flag):
                code, out, err = self.router(['job', 'replace-run', display, '--instance', self.selector,
                                              '--expect-run', receipt['job_id'], '--request-id', str(uuid4()),
                                              '--reason', 'retry', flag, value])
                self.assertEqual((code, out), (1, ''), err)
                self.assertIn('takes no ' + flag, err)
                # `job replace-run J` reaches its owner with J pinned to the full Job identity, which every exit names;
                # no rerun exit, whose --expect-run could be stale (review r2).
                self.assert_successor_exits(err, work, None)
                self.assertNotIn(' job replace-run ', err.split('\n', 1)[1])

    def test_run_verbs_on_a_job_pin_its_selected_run_and_refuse_a_stale_pin(self):
        from tools import item_selector, job_cancellation
        work = self.captures[1]['work_id']
        receipt = self.start()
        display = self.display(work)
        code, out, err = self.router(['job', 'status', display, '--instance', self.selector])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['work_id'], work)
        # `job cancel-status J` reads the Job's pinned current Run.
        code, out, err = self.router(['job', 'cancel-status', display, '--instance', self.selector])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['job_id'], receipt['job_id'])
        # A selection that changed after the pin refuses before the owning act.
        real = item_selector.job
        stale = lambda authority, value: real(authority, value)._replace(revision=0, selected_run=None)
        with mock.patch.object(item_selector, 'job', stale), mock.patch.object(job_cancellation, 'main') as act:
            code, out, err = self.router(['job', 'cancel', display, '--instance', self.selector, '--reason', 'stop'])
        self.assertNotEqual(code, 0)
        self.assertIn('selection changed after it was read', err)
        act.assert_not_called()
        # A Run identity in the Job slot names the Job that owns it.
        code, out, err = self.router(['job', 'status', receipt['job_id'], '--instance', self.selector])
        self.assertNotEqual(code, 0)
        self.assertIn('belongs to Job ' + display, err)
        # The old Run-addressed spelling is refused naming that Job, never reusing R as J.
        code, out, err = self.router(['manager', 'cancel-status', '--instance', self.selector, '--job', receipt['job_id']])
        self.assertEqual(code, 2)
        self.assertIn('use `baton-v12-stack job cancel-status ' + display + ' --run ' + receipt['job_id'] + ' --instance=' + os.path.realpath(self.selector) + '`', err)


from tests.tools import test_connected_startup


class JoinedNomination(test_connected_startup.ConnectedStartupCase):
    def no_version_control(self):
        # Nomination validates real Git objects; runtime remains deterministic.
        pass

    capture_pair = NominationCase.capture_pair
    start_argv = NominationCase.start_argv
    start = NominationCase.start
    parked = NominationCase.parked

    router = NominationCase.router
    display = NominationCase.display

    def test_job_status_names_the_paused_account_a_run_waits_on_and_its_exact_resume(self):
        """05U round 2 (review item 4): the installed `job status J` shows
        WAITING, `account <A> is paused` and the exact resume command, over a
        really installed and serving instance. SIMULATED: only the registry
        resolution of the fixture workers' credential references."""
        import shlex
        from baton_v12.job_manager import account_pause, worker_lock
        from tests.tools import test_cli_help as cli
        from tools import account_identities

        def resolved(deployment, *, worker_id, **given):
            # 09H: any worker serves any stage (084L5, 084B2d), so a reviewer on another account would take the
            # implementation; every worker of this pool is on the paused account.
            return dict(accounts=['claude-team'], unresolved=[])

        def status():
            code, out, err = self.router(['job', 'status', display, '--instance', self.selector])
            self.assertEqual(code, 0, err)
            return json.loads(out)

        with mock.patch.object(account_identities, 'of_deployment', resolved):
            held = self.deployment()
            self.capture_pair()
            self.ticked(held, rounds=3)
            receipt = self.start()
            display = self.display(self.captures[1]['work_id'])
            account_pause.pause(held['jobs'], self.owner, operation_id='pause-team', account='claude-team', reason='weekly limit')
            self.adopted(held)
            self.ticked(held, rounds=4)
            # Nothing was started on the paused account, and the Run says why.
            self.assertEqual(self.engine.starts, [])
            resume = shlex.join(['baton-v12-stack', 'account', 'resume', 'claude-team', '--instance', self.selector, '--request-id',
                                 worker_lock.request_id('account', 'resume', 'claude-team', 'pause-team')])
            waiting, = status()['waiting']
            self.assertEqual((waiting['state'], waiting['phase'], waiting['reason'], waiting['fixes']),
                             ('WAITING', 'implementation', 'account claude-team is paused', [resume]))
            self.assertEqual(waiting['stage_id'], receipt['job_id'] + '/implementation')
            self.assertIn('account claude-team is paused (by baton.slaw at ', waiting['detail'])
            self.assertIn(': weekly limit)', waiting['detail'])
            self.assertEqual([(one['kind'], one['reason'], one['fix']) for one in waiting['causes']],
                             [('account-paused', 'account claude-team is paused', resume)])
            self.assertEqual(cli.invocation_problems(shlex.split(resume)[1:], cli.installed_leaves()), [])
            # The printed command, run as printed through the installed router, ends the wait.
            code, out, err = self.router(shlex.split(resume)[1:])
            self.assertEqual(code, 0, err)
            self.driven(held, self.job)
            self.assertEqual(len(self.engine.starts), 1)
            self.assertEqual(status()['waiting'], [])

    def test_restart_selection_runs_one_implementation_then_independent_review(self):
        from baton_v12.worker_manager import review_cycles
        from baton_v12.job_manager import scheduler
        held = self.deployment()
        self.capture_pair()
        self.ticked(held, rounds=3)
        self.parked(0)
        self.parked(1)
        self.assertEqual(submission.job_rows(held['jobs']), [])
        self.assertEqual(self.engine.starts, [])
        # Commit selection but interrupt before binding/activation/submission.
        bind = ProjectAdmission.bind
        def interrupt(port, operands):
            bind(port, operands)
            raise RuntimeError('simulated stop after durable selection')
        with mock.patch.object(ProjectAdmission, 'bind', interrupt), self.assertRaises(RuntimeError):
            self.start()
        self.ticked(held, rounds=3)
        self.assertEqual(self.engine.starts, [])
        held['composed'].close()
        held['composed'] = None
        taken = SimpleNamespace(authority_uuid=self.owned['authority_uuid'], store=self.owned['job_store'], control=self.owned['control_store'])
        self.assertIsNotNone(job_manager._answer_requests(taken, held['jobs'], held['control']))
        receipt = self.start()
        self.adopted(held)
        stage = self.driven(held, self.job)
        implementation = stage['attempt_id']
        work = self.captures[1]['work_id']
        self.assertEqual(stage['work_id'], work)
        self.assertNotEqual(work, creation.generated_work_id(self.owned['authority_uuid'], self.job))
        task = self.delivered_task(held, implementation)
        self.assertIn('Implement objective B', task)
        self.assertIn(self.creation_project, task)
        self.assertIn(work, task)
        running = dict(held)  # The simulated container keeps its original mounted delivery.
        # Restart with the original runtime still running; fresh client replays
        # the receipt, and ordinary reconciliation must not launch another turn.
        self.adopted(held)
        child = subprocess.run([sys.executable, '-m', 'tools.job_manager', *self.start_argv()],
            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=45)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(json.loads(child.stdout), receipt)
        self.ticked(held, rounds=3)
        self.assertEqual(len(self.engine.starts), 1)
        # Use the recovered role preparation, then the ordinary result intake.
        self.assertEqual(self.turn(running, 'implementation', implementation, self.job), 0)
        self.assertEqual(len(self.produced), 1)
        review = self.driven(held, self.job, kind='review')
        reviewer = self.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'],
            generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        self.assertEqual(review['work_id'], work)
        self.assertIn(self.creation_project, self.delivered_task(held, review['attempt_id']))
        self.assertIn(work, self.delivered_task(held, review['attempt_id']))
        self.assertEqual(creation.project_binding_of(held['jobs'], self.job)['project_uuid'], self.creation_project)
        self._judging = self.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(self.turn(held, 'review', review['attempt_id'], self.job), 0)
        self.driven(held, self.job, kind='review', want='completed')
        self.assertEqual(len(self.engine.starts), 2)
        self.assertEqual(len(self.produced), 1)
        allocations = scheduler.allocation_rows(held['jobs'])
        self.assertEqual(len(allocations), 2)
        self.assertEqual({a['stage_id'] for a in allocations}, {self.job + '/implementation', self.job + '/review'})
        self.assertEqual(len({a['canonical_principal'] for a in allocations}), 2)
        self.assertEqual(len(submission.job_rows(held['jobs'])), 1)
        self.assertEqual(len(submission.submission_rows(held['jobs'])), 1)
        self.parked(0)
