"""Owner delivery citations through the installed CLI and real disposable stores.

No live engine, provider or main repository is used. Citations are owner
attestations; these tests do not manufacture review/integration receipts.
"""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from baton_v12.authority import Authority, Refusal, V12
from baton_v12.authority import satisfied_elsewhere
from baton_v12.job_manager import scheduler, work_views
from tools import stack_command, disposition_command
from tests.tools import test_connected_creation, test_parked_work_nomination

UUID = '0123456789abcdef0123456789abcdef'
WORK = '0123abcd-W1'
OTHER = '0123abcd-W2'
OWNER = 'baton.slaw'
COMMIT = 'a' * 40


def invoke(arguments):
    # 01L S6b: installed as `job satisfied-elsewhere J` / `job decisions J`;
    # `close` is the owning parser (`job close` composes it with the Run).
    # A repeated --work is resolved as argparse did: the last one wins.
    from tools import cli_renames, command_errors, disposition_command
    arguments = list(arguments)
    while arguments.count('--work') > 1:
        at = arguments.index('--work')
        del arguments[at:at + 2]
    found = cli_renames.match(['disposition', *arguments])
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = (disposition_command.main(arguments) if found[0].new in (('job', 'close'), ('job', 'decisions'))
                    else stack_command.main(found[1]))
        except command_errors.CommandRefusal as refusal:
            command_errors.diagnostic('refused: ' + str(refusal), file=err)
            code = 2
    return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()


class SatisfiedElsewhere(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='satisfied-elsewhere-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = str(self.root / 'authority.db')
        with Authority.create(self.store, authority_uuid=UUID) as authority:
            authority.create_work(WORK, 'impl', contract=V12, phase='parked', operation_id='create')
            authority.grant_capability(OWNER, 'close', scope=authority.project_work(WORK)['scope'])

    def base(self):
        return ['--authority-store', self.store, '--authority-uuid', UUID, '--work', WORK]

    def close(self, **changes):
        operands = dict(participant=OWNER, operation_id='elsewhere', rationale='Objective delivered by the consolidated change',
                        evidence_kind='main-commit', evidence_reference=COMMIT)
        operands.update(changes)
        argv = ['satisfied-elsewhere', *self.base()]
        for key, value in operands.items():
            if value is not None:
                argv += ['--request-id' if key == 'operation_id' else '--' + key.replace('_', '-'), value]
        return invoke(argv)

    def read(self):
        with Authority.open_readonly(self.store) as authority:
            return authority.project_work(WORK)

    def test_commit_citation_closes_without_candidate_job_or_dossier_and_is_visible(self):
        code, result, error = self.close()
        self.assertEqual(code, 0, error)
        self.assertFalse(result['replayed'])
        self.assertFalse(result['acceptance']['required'])
        self.assertEqual(result['preserved'], dict(evidence=[], dossier=None, proposals=[]))
        work = self.read()
        self.assertEqual((work['status'], work['phase'], work['outcome']), ('closed', None, 'satisfied-elsewhere'))
        self.assertEqual(work['delivery_evidence'], result['delivery_evidence'])
        self.assertEqual(work['close_decision']['endpoint'], OWNER)
        code, pending, error = invoke(['pending', *self.base()])
        self.assertEqual(code, 0, error)
        self.assertIsNone(pending['closure_acceptance'])
        self.assertEqual(pending['delivery_evidence']['reference'], COMMIT)
        self.assertEqual(pending['rationale'], result['rationale'])
        self.assertEqual(pending['owner_action'], 'closed')
        with Authority.open_readonly(self.store) as authority:
            snapshot = authority.work_snapshot()
            self.assertEqual(authority.proposals_of(WORK), [])
            # The immutable operation history retains actor, prose and citation,
            # even when there was never an assignment to emit an ending event.
            history = authority.operation_record('elsewhere:close')
            self.assertIn(COMMIT, history['signature'])
            self.assertIn('satisfied-elsewhere', history['signature'])
            self.assertIn(result['rationale'], history['signature'])
            self.assertEqual(authority.assignment_events(WORK), [])
        document = dict(jobs=[], **work_views.join(dict(jobs=[]), snapshot, [], {}))
        self.assertEqual(len(work_views.backlog(document)), 1)
        view = work_views.view(document, document['works'][0])
        self.assertEqual(view['headline'], 'CLOSED — SATISFIED ELSEWHERE')
        self.assertIn(COMMIT, '\n'.join(view['details']))
        self.assertIn(result['rationale'], '\n'.join(view['details']))

    def test_all_evidence_kinds_are_typed_and_durable(self):
        for number, (kind, reference) in enumerate((('work', OTHER), ('job', 'delivering-job-uuid'), ('main-commit', 'b' * 64))):
            with self.subTest(kind=kind):
                target = f'0123abcd-W{number + 10}'
                with Authority.open(self.store) as authority:
                    authority.create_work(target, 'impl', contract=V12, operation_id='create-' + kind)
                code, result, error = self.close(work=target, operation_id='close-' + kind,
                                                 evidence_kind=kind, evidence_reference=reference)
                self.assertEqual(code, 0, error)
                with Authority.open_readonly(self.store) as authority:
                    self.assertEqual(authority.project_work(target)['delivery_evidence'],
                                     dict(schema=satisfied_elsewhere.SCHEMA, kind=kind, reference=reference))

    def test_exact_replay_after_restart_and_conflicting_replays(self):
        code, first, error = self.close()
        self.assertEqual(code, 0, error)
        before = self.read()
        code, replay, error = self.close()
        self.assertEqual(code, 0, error)
        self.assertTrue(replay['replayed'])
        self.assertEqual(first['closed'], replay['closed'])
        self.assertEqual(first['request'], replay['request'])
        for change in (dict(rationale='Different reason'), dict(evidence_reference='b' * 40),
                       dict(evidence_kind='job'), dict(participant='baton.other'),
                       dict(operation_id='another-close')):
            with self.subTest(change=change):
                self.assertEqual(self.close(**change)[0], 2)
                self.assertEqual(self.read(), before)
        code, _, _ = invoke(['close', *self.base(), '--participant', OWNER, '--request-id', 'elsewhere',
                             '--outcome', 'cancelled', '--rationale', 'different decision'])
        self.assertEqual(code, 2)

    def test_malformed_missing_self_and_blank_evidence_refuse_before_binding(self):
        for change in (dict(rationale='   '), dict(evidence_reference=''), dict(evidence_reference='HEAD'),
                       dict(evidence_reference='abc123'), dict(evidence_kind='work', evidence_reference=WORK),
                       dict(evidence_kind='work', evidence_reference='01B'), dict(evidence_kind='job', evidence_reference=' '),
                       dict(rationale='forged ' + satisfied_elsewhere.MARKER)):
            with self.subTest(change=change):
                self.assertEqual(self.close(**change)[0], 2)
                self.assertEqual(self.read()['status'], 'open')
                with Authority.open_readonly(self.store) as authority:
                    self.assertIsNone(authority.operation_result('elsewhere'))
        for change in (dict(evidence_kind=None), dict(evidence_reference=None), dict(rationale=None)):
            with self.subTest(change=change), self.assertRaises(SystemExit) as stopped:
                self.close(**change)
            self.assertEqual(stopped.exception.code, 2)
        with Authority.open(self.store) as authority, self.assertRaisesRegex(Refusal, 'typed delivering evidence'):
            authority.session(OWNER).close(dict(work_id=WORK, operation_id='raw', outcome='satisfied-elsewhere', rationale='no evidence'))
        self.assertEqual(invoke(['close', *self.base(), '--participant', OWNER, '--request-id', 'raw-cli',
                                 '--outcome', 'satisfied-elsewhere', '--rationale', 'no evidence'])[0], 2)

    def test_authorization_and_exact_assignment_are_required_and_ending_settles(self):
        self.assertEqual(self.close(participant='baton.stranger')[0], 2)
        with Authority.open(self.store) as authority:
            self.assertIsNone(authority.operation_result('elsewhere'))
            authority.create_work(OTHER, 'impl', contract=V12, operation_id='create-other')
            authority.add_route_handler('impl', 'baton.impl')
            assignment = authority.session('baton.impl').claim(dict(work_id=OTHER, operation_id='claim'))['assignment']
        self.assertEqual(self.close(work=OTHER)[0], 2)
        path = self.root / 'assignment.json'
        path.write_text(json.dumps(dict(assignment, generation=assignment['generation'] + 1)))
        self.assertEqual(self.close(work=OTHER, expect_assignment=str(path), operation_id='stale')[0], 2)
        path.write_text(json.dumps(assignment))
        code, result, error = self.close(work=OTHER, expect_assignment=str(path))
        self.assertEqual(code, 0, error)
        with Authority.open_readonly(self.store) as authority:
            events = authority.assignment_events(OTHER)
            self.assertEqual(len(events), 2)
            self.assertEqual(events[-1]['cause'], 'close:satisfied-elsewhere')
            self.assertIn(COMMIT, events[-1]['reason'])
            self.assertTrue(scheduler.assignment_ending(assignment, events[-1]))
            self.assertIsNone(authority.assignment_of(OTHER))
        self.assertEqual(self.close(work=OTHER)[0], 2)  # cannot drop the precondition on replay
        self.assertEqual(self.close(work=OTHER, expect_assignment=str(path))[0], 0)

    def test_interruption_after_binding_resumes_one_close(self):
        original = disposition_command._bind
        def interrupt(*args):
            original(*args)
            raise RuntimeError('simulated process loss after binding')
        with mock.patch.object(disposition_command, '_bind', side_effect=interrupt), self.assertRaises(RuntimeError):
            self.close()
        self.assertEqual(self.read()['status'], 'open')
        self.assertEqual(self.close(evidence_reference='b' * 40)[0], 2)
        self.assertEqual(self.close()[0], 0)
        self.assertTrue(self.close()[1]['replayed'])

    def test_cancelled_and_rejected_remain_distinct_and_preserve_their_plain_rationale(self):
        for number, outcome in enumerate(('cancelled', 'rejected', 'non-satisfying')):
            work = f'0123abcd-W{number + 20}'
            with Authority.open(self.store) as authority:
                authority.create_work(work, 'impl', contract=V12, operation_id='create-' + outcome)
            args = ['close', *self.base(), '--work', work, '--participant', OWNER,
                    '--request-id', 'close-' + outcome, '--outcome', outcome, '--rationale', 'Original reason']
            code, first, error = invoke(args)
            self.assertEqual(code, 0, error)
            self.assertEqual(invoke(args)[1]['closed'], first['closed'])
            with Authority.open_readonly(self.store) as authority:
                projected = authority.project_work(work)
                self.assertEqual(projected['outcome'], outcome)
                self.assertEqual(projected['rationale'], 'Original reason')
                self.assertNotIn('delivery_evidence', projected)

    def test_help_documents_verb_and_required_evidence_without_store(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(stack_command.main(['job', 'satisfied-elsewhere', '--help']), 0)
        for text in ('--evidence-kind', '--evidence-reference', '--rationale', 'main-commit', 'owner citation'):
            self.assertIn(text, output.getvalue())


class CapturedWork(test_connected_creation.ConnectedCreationCase):
    def test_captured_objective_without_job_closes_and_work_show_preserves_history(self):
        from tools import work_command
        from baton_v12.job_manager import reading
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        test_parked_work_nomination.NominationCase.capture_pair(self)
        work = self.captures[0]['work_id']
        with Authority.open(self.owned['authority_store']) as authority:
            authority.grant_capability(OWNER, 'close', scope=authority.project_work(work)['scope'])
        args = ['satisfied-elsewhere', '--authority-store', self.owned['authority_store'],
                '--authority-uuid', self.owned['authority_uuid'], '--participant', OWNER, '--work', work,
                '--request-id', 'captured-close', '--rationale', 'Objective delivered in the shared change',
                '--evidence-kind', 'work', '--evidence-reference', self.captures[1]['work_id']]
        code, result, error = invoke(args)
        self.assertEqual(code, 0, error)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(work_command.main(['show', '--instance', self.selector,
                                                '--work', self.captures[0]['display_id']]), 0)
        shown = json.loads(out.getvalue())
        self.assertEqual(shown['capture'], self.captures[0])
        self.assertIsNone(shown['nomination'])
        self.assertEqual(shown['work']['delivery_evidence'], result['delivery_evidence'])
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                       incarnation='observer', clock=lambda: '2026-12-11T00:00:00.000Z', authority_store=self.owned['authority_store'])
        self.assertEqual(document['jobs'], [])
        found = next(row for row in work_views.backlog(document) if row['work_id'] == work)
        self.assertEqual(work_views.view(document, found)['headline'], 'CLOSED — SATISFIED ELSEWHERE')
        self.assertEqual(invoke(args)[1]['closed'], result['closed'])
