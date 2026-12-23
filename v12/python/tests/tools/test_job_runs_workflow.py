"""01L S8 (Job 02I): the worked 00H Job/Run flow on the installed nouns.

One Job, end to end, through the installed source dispatcher
(`tools.stack_command`), the real Authority, Run store and Worker Manager
stores, the shared status reader and the TUI:

  the held Run (00H's e91df7bc shape: a reviewed implementation whose worker
  then declared `unable`), one replacement accepted while admissions are
  drained, the safe dispatch after resume, the independent review history the
  successor inherits, the satisfying Run, the dependent Job's readiness, and
  the Job's archive and restore.

SIMULATED, AND NOTHING ELSE: the container engine (`_ConcurrentEngine`), the
provider inside the workload (`scripted_agent`), the checkpoint profile and the
installed one-folder runtime, exactly as `test_connected_startup` names them.
09I: the in-place conversion this flow began with retired with schema 19
(084L, DESIGN SCH-1c/DEP-3a); the flow starts from the current stores. No live provider, engine,
Docker or deployment is reached; no live qualification is claimed.
"""
from tools import cli_renames  # 05A: installed flag spellings
import contextlib
import io
import json
import unittest
from unittest import mock
from uuid import uuid4

from tests.job_manager import test_run_replacement_dispatch as dispatch


class TheWorkedJobRunFlow(unittest.TestCase):
    maxDiff = None

    def router(self, *argv):
        from unittest import mock
        from tools import stack, stack_command
        out, err = io.StringIO(), io.StringIO()
        # The stack's own verbs bind sys.stdout when the module loads; hand them this stream.
        lifecycle, admin = stack.main, stack.admin_main
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(stack, 'main', lambda argv=None, **named: lifecycle(argv, **dict(named, stream=out))), \
                mock.patch.object(stack, 'admin_main', lambda argv, **named: admin(argv, **dict(named, stream=named.get('stream') or out))):
            try:
                code = stack_command.cli(list(argv))
            except SystemExit as exit_:
                code = exit_.code
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        return out.getvalue()

    def refused(self, *argv):
        """What a refused command says (non-zero exit, or its refusal raised)."""
        from tools import stack_command
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = stack_command.cli(list(argv))
            except SystemExit as exit_:
                code = exit_.code
            except Exception as refusal:  # noqa: BLE001 -- the refusal's own text is what is asserted
                code, _ = 1, err.write(str(getattr(refusal, 'message', refusal)))
        self.assertNotEqual(code, 0, out.getvalue())
        return err.getvalue() + out.getvalue()

    def answer(self, *argv):
        said = self.router(*argv)
        try:
            return json.loads(said)
        except ValueError:
            self.fail(repr(argv) + " printed " + repr(said[-3000:]))

    def status(self, sel, archive='all'):
        """The installed `status --json`: the shared reader every consumer (TUI, monitor, viewer) is fed."""
        return self.answer('status', '--instance', sel, '--json', '--archive', archive)

    def work_row(self, document, work):
        return next(one for one in document['works'] if one['work_id'] == work)

    def listed(self, document, archive='visible'):
        """The Run ids the TUI lists, one per Job, for that archive filter."""
        from tools import job_tui, job_viewer
        return job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True), archive=archive).ids()

    def identities(self, owned, works):
        """The identity sets the flow must keep: Jobs and display ids, Runs, and each Job's Run history."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import JobStore, submission
        with Authority.open_readonly(owned['authority_store']) as authority:
            jobs = {work: (authority.work_display_id(work), authority.job_runs(work)) for work in works}
        with JobStore.open(owned['job_store'], authority_uuid=owned['authority_uuid'], incarnation='02I-reader', clock=lambda: '2026-12-15T00:00:00.000Z') as store:
            runs = sorted(row['job_id'] for row in submission.job_rows(store))
        return jobs, runs

    def restarted(self, case, held):
        """Stop serving and serve again over the same stores, as the build that wrote the held Run stopped and this
        one started. 09I: the in-place conversion this step also ran retired with schema 19 (084L, DEP-3a)."""
        from baton_v12.job_manager import JobStore
        from tests.job_manager import fixtures
        owned = case.owned
        held['composed'].close()
        held['composed'] = None
        held['jobs'].close()
        held['jobs'] = JobStore.open(owned['job_store'], authority_uuid=owned['authority_uuid'], incarnation='serving-2', clock=lambda: fixtures.NOW)
        self.addCleanup(held['jobs'].close)
        case.adopted(held)

    def replays_over_a_changed_catalog(self, sel, replace, binding, *while_changed):
        """05Q review r4 (owner blocker 2): THE COMPLETED REQUEST REPLAYS BEFORE THE CURRENT CATALOG IS CHECKED. The
        instance's overlay is edited after the replacement was accepted (the active pool generation now froze another
        scale): REPLACE replays its BINDING, then each of WHILE_CHANGED runs; with the overlay removed again it still
        replays."""
        from pathlib import Path
        from baton_v12.job_manager import model_catalog
        from tools import instance
        overlay = Path(model_catalog.overlay_path(instance.read(sel)['destination']))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({'schema': model_catalog.SCHEMA, 'models': [
            {'pattern': 'claude-opus-5-5@max', 'vendor': 'anthropic', 'family': 'opus', 'tier': 5, 'fitted_for': []}]}))
        try:
            self.assertEqual(self.answer(*replace), binding)
            for check in while_changed:
                check()
        finally:
            overlay.unlink()
        self.assertEqual(self.answer(*replace), binding)

    def test_job_status_shows_a_replacement_runs_wait_on_a_paused_account(self):
        """05U round 3 (rule U3; review blocker 4): the installed `job status J`
        read its waits from the NOMINATED Run, which a replacement leaves
        behind, so a replacement Run waiting on a paused account showed
        nothing. It reads the Job's current Runs from the Authority's Run
        selection.

        The real installed instance, Authority, Run store and replacement
        owners; deterministic provider and engine. SIMULATED: the producers'
        frozen broker account, which a serving deployment resolves from a
        credential registry these fixture workers do not have."""
        import shlex
        from baton_v12.job_manager import account_pause, worker_lock
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self)
        sel, work, held_run = case.selector, case.captures[1]['work_id'], case.job
        job = held['composed'].authority.work_display_id(work)
        producers = {one['worker_id'] for one in case.configuration()['workers'] if one['role'] == 'implementation'}
        account_pause.record_identities(held['jobs'], {worker: dict(accounts=['claude-team'], unresolved=[]) for worker in producers},
                                        source='fixture')
        # Round 4 (U2'): every delivery resolves the worker's mapping again, so the SIMULATION is at the resolver
        # too, and says what was frozen.
        from unittest import mock
        from tools import account_identities
        simulated = mock.patch.object(account_identities, 'of_deployment', lambda deployment, *, worker_id, **given: dict(
            accounts=['claude-team'] if worker_id in producers else [], unresolved=[]))
        simulated.start()
        self.addCleanup(simulated.stop)
        account_pause.pause(held['jobs'], case.owner, operation_id='pause-team', account='claude-team', reason='weekly limit')
        successor = dispatch.ReplaceRunCommand.command(self, case)['run_id']
        starts = len(case.engine.starts)
        case.ticked(held, rounds=4)
        # Nothing of the replacement started on the paused account.
        self.assertEqual(len(case.engine.starts), starts)
        shown = self.answer('job', 'status', job, '--instance', sel)
        # The nomination still names the first Run; the wait is the replacement Run's.
        self.assertEqual(shown['nomination']['selection']['job_id'], held_run)
        self.assertNotEqual(successor, held_run)
        resume = shlex.join(['baton-v12-stack', 'account', 'resume', 'claude-team', '--instance', sel, '--request-id',
                             worker_lock.request_id('account', 'resume', 'claude-team', 'pause-team')])
        waiting, = shown['waiting']
        self.assertEqual((waiting['run'], waiting['stage_id'], waiting['state'], waiting['phase'], waiting['reason'], waiting['fixes']),
                         (successor, successor + '/implementation', 'WAITING', 'implementation', 'account claude-team is paused', [resume]))
        self.assertIn(': weekly limit)', waiting['detail'])
        # Round 4 (rule U3): THE CURRENT RUNS ARE READ FROM THE RUN SELECTION AND NOTHING ELSE. A selection that
        # cannot be read is UNKNOWN with where to look; round 3 fell back to the nominated Run here, which is the
        # superseded first Run and waits on nothing, so the Job silently showed no wait at all.
        from baton_v12.authority import Authority, Refusal
        from tests.tools import test_cli_help as cli
        import contextlib
        import io
        from tools import work_show

        def leaf():
            """The leaf `job status J` dispatches to, asked directly."""
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(work_show.main(['--instance', sel, '--work', work]), 0)
            return json.loads(out.getvalue())

        self.assertEqual(leaf()['waiting'], [waiting])
        with mock.patch.object(Authority, 'job_runs', side_effect=Refusal('ambiguous original Run association for ' + work)):
            unread = leaf()
        unknown, = unread['waiting']
        listing = shlex.join(['baton-v12-stack', 'status', '--instance', sel])
        self.assertEqual((unknown['state'], unknown['fixes']), ('UNKNOWN', [listing]))
        self.assertEqual(unknown['reason'], "this Job's current Run selection could not be read (ambiguous original Run association "
                         'for ' + work + '), so which Run is current and what it waits on is unknown, not absent')
        self.assertIn('the original nomination is not shown in its place', unknown['detail'])
        self.assertIn('No supported command repairs a Run selection', unknown['detail'])
        # 081 (review r1): the current Run's verification is UNKNOWN too, never a null that reads as "none".
        self.assertEqual(unread['verification'], dict(state='UNKNOWN', reason=unknown['reason']))
        self.assertEqual(cli.invocation_problems(shlex.split(listing)[1:], cli.installed_leaves()), [])
        self.assertEqual(unread['nomination'], shown['nomination'])  # the rest of the recovery view is still there
        # THE INSTALLED `job status J` SAYS THE SAME: the `job` router, which pins the selection for every act,
        # lets this one read-only view through instead of refusing before it could report UNKNOWN.
        with mock.patch.object(Authority, 'job_runs', side_effect=Refusal('ambiguous original Run association for ' + work)):
            self.assertEqual(self.answer('job', 'status', job, '--instance', sel), unread)
            # An ACT on the same Job still refuses on the unreadable selection, naming where to look.
            from tools import stack_command
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                try:
                    code = stack_command.cli(['job', 'prerequisites', job, '--instance', sel])
                except SystemExit as exit_:
                    code = exit_.code
            self.assertEqual(code, 2, err.getvalue())
            self.assertIn('ambiguous original Run association for ' + work + '. List Jobs with `baton-v12-stack status', err.getvalue())
        self.assertEqual(self.answer('job', 'status', job, '--instance', sel), shown)
        # AND INDEPENDENTLY OF THE NOMINATION: with none to read, the current Run's wait is still shown.
        with mock.patch.object(Authority, 'work_selection', return_value=None):
            bare = leaf()
        self.assertEqual((bare['nomination'], bare['admission'], bare['waiting']), (None, 'not-selected', [waiting]))
        # The printed command, run as printed, ends the wait and the replacement Run starts.
        self.router(*shlex.split(resume)[1:])
        case.driven(held, successor)
        self.assertEqual(len(case.engine.starts), starts + 1)
        self.assertEqual(self.answer('job', 'status', job, '--instance', sel)['waiting'], [])

    def test_replace_run_tier_is_journalled_and_bound_to_its_request(self):
        """05C/05Q (SCH-3c), split from the 00H flow by 09I (review r1 5): the installed `job replace-run --tier`
        journals the owner's tier for the Job, and the tier is part of its request -- an interrupted request that
        recorded it cannot finish without it (05Q review r5 R1), and the completed one replays its receipt and tier
        over a changed catalog while another tier, or none, refuses (r4 blocker 2). Before dispatch: with no tier map
        frozen the successor is the owner DECISION 084L4 names (DESIGN "Tier map"), which this fixture's providerless
        workers cannot map, so it is never admitted here."""
        from baton_v12.job_manager import cost_tier
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self)
        sel, work, held_run = case.selector, case.captures[1]['work_id'], case.job
        authority = held['composed'].authority
        job = authority.work_display_id(work)
        request = str(uuid4())
        replace = ('job', 'replace-run', job, '--instance', sel, '--expect-run', held_run, '--request-id', request,
                   '--reason', 'Fresh Run of the unchanged objective', '--tier', '2')
        # R1: a request interrupted after it recorded its tier (journalled here as a build before request bindings
        # journalled it) cannot be finished without it.
        cost_tier.record_owner_tier(held['jobs'], work_id=work, tier=2, request_id=request, origin='job replace-run')
        self.assertIn('is already bound to `job replace-run` by an earlier build with other arguments: --tier (recorded 2, '
                      'this command omits it)', self.refused(*replace[:-2]))
        self.assertEqual(authority.job_runs(work)['selected_job_id'], held_run)
        self.assertIsNone(authority.operation_result('owner-request:' + request))
        binding = self.answer(*replace)
        self.assertEqual((binding['tier'], binding['predecessor']), (2, held_run))
        self.assertEqual(cost_tier.owner_tier(held['jobs'], work)['origin'], 'job replace-run')
        bound = authority.operation_result('owner-request:' + request)
        self.assertEqual((bound['verb'], bound['arguments']), ('job replace-run', dict(
            job=work, expect_run=held_run, reason='Fresh Run of the unchanged objective', tier=2)))
        # r4 blocker 2: over a changed catalog another tier, or none, still refuses.
        self.replays_over_a_changed_catalog(
            sel, replace, binding,
            lambda: self.assertIn('with other arguments: --tier (recorded 2, this command names 3)', self.refused(*replace[:-1], '3')),
            lambda: self.assertIn('with other arguments: --tier (recorded 2, this command omits it)', self.refused(*replace[:-2])),
            lambda: self.assertEqual(cost_tier.owner_tier(held['jobs'], work)['tier'], 2))
        starts = len(case.engine.starts)
        case.ticked(held, rounds=3)
        self.assertEqual(len(case.engine.starts), starts)
        held_back = case.stage_of(held, binding['run_id'])
        self.assertEqual((held_back['state'], held_back['admission_impossible']['filter']), ('queued', 'cost-tier'))
        self.assertIn("the owner's tier 2 (named with job replace-run --tier)", held_back['admission_impossible']['cause'])

    def test_a_fresh_replace_run_tier_journals_the_owners_tier(self):
        """Review r2 EDGE: the request above was interrupted after its tier was recorded, so it cannot show the
        replacement journalling the tier itself. A fresh `job replace-run --tier`, with no tier recorded for the Job,
        records it under its own request id."""
        from baton_v12.job_manager import cost_tier
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self)
        sel, work, held_run = case.selector, case.captures[1]['work_id'], case.job
        job = held['composed'].authority.work_display_id(work)
        self.assertIsNone(cost_tier.owner_tier(held['jobs'], work))
        request = str(uuid4())
        binding = self.answer('job', 'replace-run', job, '--instance', sel, '--expect-run', held_run, '--request-id', request,
                              '--reason', 'Fresh Run of the unchanged objective', '--tier', '2')
        self.assertEqual((binding['tier'], binding['predecessor']), (2, held_run))
        recorded = cost_tier.owner_tier(held['jobs'], work)
        self.assertEqual((recorded['tier'], recorded['origin'], recorded['request_id']), (2, 'job replace-run', request))

    def test_the_00H_flow_on_the_installed_nouns(self):
        from baton_v12.job_manager import scheduler, work_dependencies, worker_inbox
        from baton_v12.worker_manager import review_cycles
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self, reviewed=True)
        # Deterministic checkpoint-profile boundary, as in JoinedDispatch.
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        sel = case.selector
        work, dependent, held_run = case.captures[1]['work_id'], case.captures[0]['work_id'], case.job

        # 0. THE ORIGINAL SELECTION. 09I: the step that converted the held Run's pre-01L stores in place with
        # `admin authority-store` / `admin run-store` retired with schema 19 (Job 084L, DESIGN SCH-1c, owner
        # 2026-12-21: this build's Job store is schema 20 with no converter from 19; the upgrade is `job export` /
        # `job load`, DEP-3a). The identity sets are taken here, and the original selection replays to its
        # original receipt.
        works = sorted(capture['work_id'] for capture in case.captures)
        before = self.identities(case.owned, works)
        self.restarted(case, held)
        self.assertEqual(self.identities(case.owned, works), before)
        at = case.start_argv().index('--work')
        start = case.start_argv()
        self.assertEqual(self.answer(*cli_renames.flag_user(['job', 'schedule', case.captures[1]['work_id'], *start[1:at], *start[at + 2:]])), first)
        authority = held['composed'].authority
        job, other = authority.work_display_id(work), authority.work_display_id(dependent)
        prior_review = self.checkpoint

        # 1. THE HELD RUN. One Job row, its only Run FAILED after an independent
        # review asked for changes; the dependent Job waits on it.
        document = self.status(sel)
        self.assertEqual(self.work_row(document, work)['run_selection'], dict(acting_job_id=held_run, selected_job_id=held_run))
        self.assertEqual([one for one in self.listed(document) if one == held_run], [held_run])
        edge_args = ('job', 'prerequisite', 'add', other, '--instance', sel, '--requires', job, '--request-id', str(uuid4()))
        edge = self.answer(*edge_args)
        self.assertFalse(work_dependencies.evaluate(held['jobs'], authority, dependent)['ready'])

        # 2. ONE REPLACEMENT, ACCEPTED WHILE ADMISSIONS ARE DRAINED.
        drain = self.answer('scheduler', 'drain', '--instance', sel, '--request-id', 'drain-00H', '--reason', 'Hold dispatch over the replacement')
        request = str(uuid4())
        replace = ('job', 'replace-run', job, '--instance', sel, '--expect-run', held_run, '--request-id', request,
                   '--reason', 'Fresh Run of the unchanged objective')
        # 09I: THE REPLACEMENT NAMES NO --tier. Job 084L4 (DESIGN "Tier map", owner rulings 2026-12-20/21): a Run
        # asking for a tier while the active pool generation froze no tier map is an owner DECISION, and this
        # fixture's workers have no provider a map could name, so a `--tier 2` successor is never admitted here.
        # The tier's journalling and request binding (05Q review r5 R1, r4 blocker 2) are
        # `test_replace_run_tier_is_journalled_and_bound_to_its_request`'s; this flow keeps the rest.
        self.assertEqual(authority.job_runs(work)['selected_job_id'], held_run)
        self.assertIsNone(authority.operation_result('owner-request:' + request))
        # Review r7 (A3): AN IDENTICAL REPLACEMENT COMPLETES BETWEEN THIS COMMAND'S READ OF THE RESERVATION AND
        # THE AUTHORITY'S MATCH (the same command, run to completion at the moment this one asks the Authority).
        # The retry matches the binding, reads the reservation again and returns the original receipt -- the
        # successor that request elected -- instead of refusing the selection that request itself changed.
        from tools import owner_request
        match, raced = owner_request.matched, []

        def completed_meanwhile(*operands, **named):
            if not raced:
                raced.append(None)
                raced[0] = self.answer(*replace)
            return match(*operands, **named)
        with mock.patch.object(owner_request, 'matched', side_effect=completed_meanwhile):
            binding = self.answer(*replace)
        self.assertEqual(binding, raced[0])
        self.assertEqual(authority.job_runs(work)['selected_job_id'], binding['run_id'])
        successor = binding['run_id']
        self.assertEqual(binding['predecessor'], held_run)
        evidence = prior_review['evidence']
        self.assertEqual(binding['retained'], dict(head=evidence['head'], tree=evidence['tree'], producing_attempt=self.producer))
        self.assertEqual(self.answer(*replace), binding)
        # Owner ruling 2026-12-16 (05Q review r6): ONE REQUEST ID, ONE COMPLETE REQUEST, bound by the
        # Authority and matched before any selection check.
        bound = authority.operation_result('owner-request:' + request)
        self.assertEqual((bound['verb'], bound['arguments']), ('job replace-run', dict(
            job=work, expect_run=held_run, reason='Fresh Run of the unchanged objective', tier=None)))
        # Blocker 3: the Job's Run selection changed between the dispatcher's read of J and the act (SIMULATED:
        # the dispatcher is handed the pin of the selection before this replacement). The completed request
        # still replays its receipt; nothing refuses it for the selection.
        from tools import item_selector
        read = item_selector.job
        with mock.patch.object(item_selector, 'job', side_effect=lambda *operands: read(*operands)._replace(
                revision=read(*operands).revision - 1, selected_run=held_run)) as stale:
            self.assertEqual(self.answer(*replace), binding)
        self.assertTrue(stale.called)
        # The id means this replacement and nothing else: other arguments, and another command, refuse.
        self.assertIn("--reason (recorded 'Fresh Run of the unchanged objective', this command names 'Another reason')",
                      self.refused(*replace[:10], 'Another reason', *replace[11:]))
        self.assertIn('is already bound to `job replace-run`, and this command is `job create`', self.refused(
            'job', 'create', '--instance', sel, '--title', 'Reuses a replacement id', '--objective', 'x', '--request-id', request))
        self.assertIn('is already bound to `job replace-run`, and this command is `job revise`', self.refused(
            'job', 'revise', job, '--instance', sel, '--title', 'Reuses a replacement id', '--request-id', request))
        self.assertEqual(authority.operation_result('owner-request:' + request), bound)
        self.replays_over_a_changed_catalog(sel, replace, binding)
        runs = authority.job_runs(work)
        self.assertEqual((runs['selected_job_id'], runs['acting_job_id']), (successor, held_run))
        document = self.status(sel)
        shown = self.listed(document)
        self.assertIn(held_run, shown)
        self.assertNotIn(successor, shown)
        starts = len(case.engine.starts)
        case.ticked(held, rounds=3)
        self.assertEqual(len(case.engine.starts), starts)
        self.assertFalse(any(one['stage_id'].startswith(successor) for one in scheduler.allocation_rows(held['jobs'])))

        # 3. SAFE DISPATCH: resume, then exactly one launch, of the successor, in its own line.
        self.answer('scheduler', 'resume', '--instance', sel, '--request-id', 'resume-00H', '--epoch', str(drain['epoch']))
        new = case.driven(held, successor)
        self.assertEqual(len(case.engine.starts), starts + 1)
        self.assertEqual(authority.job_runs(work)['acting_job_id'], successor)
        self.assertNotEqual(new['attempt_id'], failed)
        self.assertNotEqual(held['composed'].deployment.line_for(held_run)['line_id'], held['composed'].deployment.line_for(successor)['line_id'])
        document = self.status(sel)
        shown = self.listed(document)
        self.assertIn(successor, shown)
        self.assertNotIn(held_run, shown)

        # 4. INDEPENDENT REVIEW HISTORY: the earlier round reaches the successor,
        # and a fresh reviewer, never the producer, judges the new candidate.
        history = worker_inbox.read(held['jobs'], authority, successor)['entries']
        reviews = [entry for entry in history if entry['kind'] == 'review-history']
        self.assertEqual(len(reviews), 1)
        self.assertIn('changes-requested', reviews[0]['body'])
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], successor), 0)
        review = case.driven(held, successor, kind='review')
        reviewer = case.worker_of(held['composed'], 'review')
        attachment = review_cycles.review_for_attempt(held['control'], attempt_id=review['attempt_id'],
            generation=reviewer.stage.deployment.generation_of(review['attempt_id']))
        checkpoint = review_cycles.checkpoint_of(held['control'], attachment['checkpoint_id'])
        case._judging = case.reviewing_agent(checkpoint['evidence'], verdict='accepted')
        self.assertEqual(case.turn(held, 'review', review['attempt_id'], successor), 0)
        case._judging = None
        case.driven(held, successor, kind='review', want='completed')
        mine = [one for one in scheduler.allocation_rows(held['jobs']) if one['stage_id'].startswith(successor)]
        self.assertEqual(sorted(one['stage_id'] for one in mine), [successor + '/implementation', successor + '/review'])
        self.assertEqual(len({one['canonical_principal'] for one in mine}), 2)

        # 5. THE SATISFYING RUN, AND THE DEPENDENT JOB'S READINESS.
        done_args = ('job', 'mark-done', job, '--instance', sel, '--request-id', str(uuid4()), '--reason', 'Owner confirms the reviewed result')
        done = self.answer(*done_args)
        self.assertEqual(self.answer(*done_args), done)
        runs = authority.job_runs(work)
        self.assertEqual((runs['satisfying_job_id'], runs['acting_job_id']), (successor, successor))
        ready = work_dependencies.evaluate(held['jobs'], authority, dependent)
        self.assertTrue(ready['ready'])
        self.assertEqual(ready['prerequisites'][0]['job_id'], successor)
        document = self.status(sel)
        self.assertTrue(self.work_row(document, dependent)['dependency_view']['ready'])
        listed = self.rendered(document)
        line = next(one for one in listed if one.startswith('JOB ' + job + ' '))
        self.assertIn(successor, line)
        self.assertTrue(line.rstrip().endswith('DONE'), line)
        self.assertIn('Earlier Runs: ' + held_run + ' SUPERSEDED', '\n'.join(listed))
        self.assertEqual(sum(one.startswith('JOB ' + job + ' ') for one in listed), 1)
        rows = self.rows(document)
        self.assertEqual((rows[successor]['headline'], rows[successor]['earlier_runs']), ('DONE', [held_run]))
        self.assertNotIn(held_run, rows)
        # 04R: the Job's row shows the Job's captured name, whichever Run acts;
        # never its Runs' names, 'Unnamed (<successor Run id>)' or a two-Jobs suffix.
        name = self.work_row(document, work)['display_name']
        runs_named = {one.get('display_name') for one in document['jobs'] if one['job_id'] in (held_run, successor)}
        self.assertNotIn(name, runs_named)  # the Run and Job names differ here
        self.assertTrue(line.startswith('JOB ' + job + ' ' + name + ' | '), line)
        self.assertEqual(rows[successor]['job_name'], name)

        # 6. ARCHIVE AND RESTORE: the Job and both its Runs leave the default
        # view together, come back together, and no Run or receipt changes.
        settled = authority.job_runs(work)
        archive = ('job', 'archive', job, '--instance', sel, '--request-id', 'archive-00H', '--json')
        archived = self.answer(*archive)
        self.assertEqual(archived['receipt']['runs'], sorted([held_run, successor]))
        self.assertEqual(self.answer(*archive)['result'], 'already archived')
        ours = {held_run, successor}
        self.assertEqual(ours & {one['job_id'] for one in self.status(sel, 'visible')['jobs']}, set())
        self.assertEqual(ours, ours & {one['job_id'] for one in self.status(sel, 'archived')['jobs']})
        document = self.status(sel)
        self.assertNotIn(successor, self.listed(document))
        self.assertEqual([one for one in self.listed(document, 'archived') if one in ours], [successor])
        held_rows = self.rows(document, archive='archived')  # 04R: the archived Job keeps its name over its superseded predecessor
        self.assertEqual((held_rows[successor]['job_name'], held_rows[successor]['earlier_runs']), (name, [held_run]))
        restore = ('job', 'restore', job, '--instance', sel, '--request-id', 'restore-00H', '--json')
        restored = self.answer(*restore)
        self.assertFalse(restored['archived'])
        self.assertEqual(ours, ours & {one['job_id'] for one in self.status(sel, 'visible')['jobs']})
        self.assertEqual([one for one in self.listed(self.status(sel)) if one in ours], [successor])
        self.assertEqual(authority.job_runs(work), settled)

        # 7. EVERY OWNER ACT REPLAYS EXACTLY: the original selection, the drain,
        # the edge, the replacement, the DONE and the archive.
        self.assertEqual(self.answer(*cli_renames.flag_user(['job', 'schedule', work, *start[1:at], *start[at + 2:]])), first)
        self.assertEqual(self.answer('scheduler', 'drain', '--instance', sel, '--request-id', 'drain-00H', '--reason', 'Hold dispatch over the replacement'), drain)
        self.assertEqual(self.answer(*edge_args), edge)
        # The replacement's receipt is unchanged; only its next step is read
        # from the present: the successor now acts.
        replayed = self.answer(*replace)
        self.assertEqual({key: value for key, value in replayed.items() if key != 'next_action'},
                         {key: value for key, value in binding.items() if key != 'next_action'})
        self.assertEqual(replayed['next_action'], 'Run ' + successor + ' is the acting Run of Job ' + job + '; follow it with `job status ' + job + '`')
        self.assertEqual(self.answer(*done_args), done)
        self.assertEqual(self.answer(*archive), archived)
        self.assertEqual(authority.job_runs(work), settled)
        self.assertEqual(self.identities(case.owned, works)[1], sorted(before[1] + [successor]))

    def rendered(self, document):
        from tools import job_viewer
        return job_viewer.render_list(job_viewer.read_snapshot(document, received_at=0), now=0, wall_now=0)

    def rows(self, document, archive='visible'):
        from tools import job_tui, job_viewer
        return {key: seen for key, seen, _ in job_tui.view_of(job_viewer.Snapshot(document, received_at=0, connected=True), archive=archive).jobs}

if __name__ == '__main__':
    unittest.main()


class ACredentialHoldPrintsExitsThatPaste(unittest.TestCase):
    """05U round 8 (P2, P3): the WAITING view of a credential hold, on the real installed instance.

    Real: the installed instance, Authority, Run store, Worker Manager, the
    replacement owners, the launch path's admission gate, the status reader and
    the viewer; the installed `job` router, parsers and item selector.
    SIMULATED, AND SAID SO: the provider and engine (the fixture's) and the
    workers' broker-account mapping (`account_identities.of_deployment`: these
    fixture workers have no credential registry). The parsing test also
    simulates the SPELLING of the instance selector, which the store derives
    from its own path (`worker_lock.selector_of`): there it names the same
    instance through a directory whose name holds an apostrophe and a space."""
    maxDiff = None
    router, answer, status = TheWorkedJobRunFlow.router, TheWorkedJobRunFlow.answer, TheWorkedJobRunFlow.status

    def held_successor(self, odd=False):
        """A Job whose first Run failed and whose replacement Run is HELD at the launch gate: reserved while its
        worker delivered claude-team, which the mapping no longer delivers when its credential would be read."""
        import os
        import shutil
        import tempfile
        from unittest import mock
        from baton_v12.job_manager import account_pause, worker_lock
        from tools import account_identities
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self)
        self.selector = case.selector
        if odd:
            link = os.path.join(tempfile.mkdtemp(prefix='v12-05U-', dir=os.path.dirname(case.root)), "O'Brien inst")
            self.addCleanup(shutil.rmtree, os.path.dirname(link), True)
            os.symlink(os.path.dirname(case.selector), link)
            self.selector = os.path.join(link, 'instance.json')
            naming = mock.patch.object(worker_lock, 'selector_of', lambda store: self.selector)
            naming.start()
            self.addCleanup(naming.stop)
            # int-r47 merge (05U x 05J): the odd SPELLING above is for printed commands only. 05J's temp-space
            # setting also derives the destination from `selector_of` and refuses a linked destination, so it
            # keeps reading the instance's own (unlinked) selector, exactly as without this simulation.
            from baton_v12.job_manager import temp_space_ledger
            real, installed = case.selector, temp_space_ledger.installed_setting

            def setting(store):
                with mock.patch.object(worker_lock, 'selector_of', lambda store: real):
                    return installed(store)
            sized = mock.patch.object(temp_space_ledger, 'installed_setting', setting)
            sized.start()
            self.addCleanup(sized.stop)
        producers = {one['worker_id'] for one in case.configuration()['workers'] if one['role'] == 'implementation'}
        self.mapping = dict(account='claude-team')

        def resolved(deployment, *, worker_id, pairs=None, **given):
            account = self.mapping['account'] if worker_id in producers else None
            if account and pairs is not None:
                pairs['operator-file', 'team'] = dict(target=('broker', account))
            return dict(accounts=[account] if account else [], unresolved=[])

        account_pause.record_identities(held['jobs'], {worker: dict(accounts=['claude-team'], unresolved=[]) for worker in producers},
                                        source='fixture')
        simulated = mock.patch.object(account_identities, 'of_deployment', resolved)
        simulated.start()
        self.addCleanup(simulated.stop)
        successor = dispatch.ReplaceRunCommand.command(self, case)['run_id']
        self.mapping['account'] = 'codex-solo'
        starts = len(case.engine.starts)
        case.ticked(held, rounds=4)
        self.assertEqual(len(case.engine.starts), starts)  # nothing of the held Run started
        return case, held, first, successor

    def printed(self, run):
        """The command lines the viewer prints for this Run's WAITING cause, exactly as printed."""
        from tools import job_observation, job_viewer
        document = self.status(self.selector)
        lines = job_viewer.render_detail(job_viewer.Snapshot(document, received_at=0, connected=True), run, now=0)
        return lines, [line.strip()[len(job_observation.COMMAND_FACT):] for line in lines
                       if line.strip().startswith(job_observation.COMMAND_FACT)]

    def parsed(self, command):
        """One printed command line, split as a shell splits it and parsed by the installed parser of its leaf."""
        import shlex
        from tools import job_command
        words = shlex.split(command)
        self.assertEqual(words[0], 'baton-v12-stack')
        row = next(one for one in cli_renames.RENAMES if one.new == tuple(words[1:3]) and one.purpose is not None)
        return words, job_command.owning_parser(row, words[3:]).parse_args(words[3:])

    def test_each_printed_exit_parses_with_the_installed_cli_and_names_this_instance_job_and_run(self):
        """P2. r7 printed both exits INSIDE the escaped WAITING sentence, so a
        selector quoted for an apostrophe no longer pasted. Each command is
        now printed verbatim on its own line: split by the shell's rules and
        parsed by the installed parser, its `--instance` is the selector
        exactly, and its Job and Run resolve through the real item selector."""
        from tools import item_selector
        case, held, first, successor = self.held_successor(odd=True)
        work = case.captures[1]['work_id']
        self.assertIn("'", self.selector)
        self.assertIn(' ', self.selector)
        lines, commands = self.printed(successor)
        self.assertEqual(len(commands), 2, lines)  # no command restores this mapping, and the view says so in prose
        cancel, replace = commands
        said = [line.strip() for line in lines]
        self.assertIn('Exit (restore): no supported command restores it; put back what this attempt was admitted with and it continues', said)
        self.assertEqual([said[said.index(one) + 1] for one in ('Exit (cancel): or cancel this Run with this command',
                                                                'Exit (re-run): then, once the Run has ended, re-run the Job with this command')],
                         ['Run exactly as shown: ' + cancel, 'Run exactly as shown: ' + replace])
        authority = held['composed'].authority
        for command, verb, slot in ((cancel, 'cancel', 'run'), (replace, 'replace-run', 'expect_run')):
            words, args = self.parsed(command)
            self.assertEqual(words[1:3], ['job', verb])
            self.assertEqual(args.instance, self.selector)        # the selector, exactly, apostrophe and space included
            pin = item_selector.job(authority, args.J)             # a real Job, by the installed Job selector
            self.assertEqual((pin.work_id, pin.selected_run), (work, successor))
            self.assertEqual(getattr(args, slot), successor)       # the held Run itself
            self.assertEqual(item_selector.run(getattr(args, slot), authority=authority, jobs=held['jobs']), successor)
            self.assertTrue(args.reason.strip())
        # THE STATUS DOCUMENT CARRIES THEM STRUCTURED, and no prose member holds a command.
        waiting, = self.answer('job', 'status', pin.display_id, '--instance', self.selector)['waiting']
        cause, = waiting['causes']
        self.assertEqual((waiting['run'], waiting['state'], cause['kind']), (successor, 'WAITING', 'account-changed'))
        self.assertEqual([(one['label'], one['command']) for one in cause['exits']],
                         [('restore', None), ('cancel', cancel), ('re-run', replace)])
        for prose in [cause['detail'], cause['reason']] + [one['text'] for one in cause['exits']]:
            self.assertFalse([mark for mark in ('baton-v12-stack', '--instance', self.selector, '`') if mark in prose], prose)

    def test_the_printed_cancel_pasted_again_after_the_job_was_re_run_leaves_the_successor_run_alone(self):
        """P3 (owner-folded data-loss concern). r7 printed `job cancel J`,
        which acts on the Job's CURRENT Run: pasted again after the Job was
        re-run, it cancelled the successor. The printed cancel names the Run
        it was issued for (`--run R`). Here both printed exits are run as
        printed (cancel, then re-run), the new Run starts, the old cancel is
        pasted again, and the new Run is still acting and takes its turn.
        The selector is the instance's own canonical one: an owner command
        (`job replace-run`) refuses any other spelling of it."""
        import shlex
        from baton_v12.job_manager import cancellation
        case, held, first, successor = self.held_successor()
        work = case.captures[1]['work_id']
        # The two commands of the hold's exit, from the one builder every credential hold prints them from; they
        # are checked against the lines the viewer actually printed at the end, so that on a tree whose printed
        # cancel does not name its Run this test fails on what that cancel then does.
        from baton_v12.job_manager import account_pause
        from tools import account_identities
        attempt, = account_pause.held_attempts(held['jobs'])
        leave = account_identities.cancel_exit(held['jobs'], self.selector, job_id=successor, attempt_id=attempt['attempt_id'],
                                               worker_id=attempt['wait']['causes'][0]['actual']['worker_id'])
        cancel, replace = leave['cancel'], leave['replace']
        lines, printed = self.printed(successor)
        # EXIT, AS PRINTED: cancel the held Run, to a terminal cancellation...
        self.router(*shlex.split(cancel)[1:])
        case.ticked(held, rounds=3)
        report = cancellation.report(held['jobs'], successor, observed_of=lambda entry: cancellation.observed_from(
            held['control'], entry['attempt']['attempt_id']), now='2099-01-01T00:00:00.000Z')
        self.assertEqual(report['shutdown'], 'complete', report['targets'])
        # ...then re-run the Job, as printed. (The mapping is what the next Run is admitted with; nothing changes it again.)
        self.mapping['account'] = 'claude-team'
        answer = json.loads(self.router(*shlex.split(replace)[1:]))
        newest = answer['run_id']
        self.assertEqual((answer['predecessor'], newest not in (successor, case.job)), (successor, True))
        new = case.driven(held, newest)
        authority = held['composed'].authority
        self.assertEqual(authority.job_runs(work)['acting_job_id'], newest)
        before = case.states(held, newest)
        # THE OLD CANCEL, PASTED AGAIN: it names the Run it was printed for, so it cannot reach the new one. It
        # answers the cancellation that Run already has, and nothing is requested of the new Run.
        again = self.answer(*shlex.split(cancel)[1:])
        self.assertEqual(again['request']['job_id'], successor)
        case.ticked(held, rounds=3)
        self.assertEqual(sorted(cancellation.requests_of(held['jobs'])), [successor])
        self.assertIsNone(cancellation.fence_of(held['jobs'], newest))
        self.assertEqual((case.states(held, newest), authority.job_runs(work)['acting_job_id']), (before, newest))
        self.assertEqual(case.turn(held, 'implementation', new['attempt_id'], newest), 0)  # still acting: it takes its turn
        # And those were the commands PRINTED for the hold, the cancel naming the held Run.
        self.assertEqual(printed, [cancel, replace])
        self.assertEqual(self.parsed(cancel)[1].run, successor)
