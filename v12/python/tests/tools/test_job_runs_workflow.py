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
The older stores the conversion starts from are produced the way the
conversion suites produce them: the current stores with the tables the old
schemas lacked dropped and their versions set back. No live provider, engine,
Docker or deployment is reached; no live qualification is claimed.
"""
from tools import cli_renames  # 05A: installed flag spellings
import contextlib
import io
import json
import unittest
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

    def contents(self, place):
        """Every table's rows with their rowids, and the meta, as the conversion's own verifier reads them."""
        from contextlib import closing
        from tools import job_store_conversion as preservation
        with closing(preservation._readonly(place)) as connection:
            return preservation._contents(connection)

    def identities(self, owned, works):
        """The identity sets a conversion must keep: Jobs and display ids, Runs, and each Job's Run history."""
        from baton_v12.authority import Authority
        from baton_v12.job_manager import JobStore, submission
        with Authority.open_readonly(owned['authority_store']) as authority:
            jobs = {work: (authority.work_display_id(work), authority.job_runs(work)) for work in works}
        with JobStore.open(owned['job_store'], authority_uuid=owned['authority_uuid'], incarnation='02I-reader', clock=lambda: '2026-12-15T00:00:00.000Z') as store:
            runs = sorted(row['job_id'] for row in submission.job_rows(store))
        return jobs, runs

    def converted(self, case, held):
        """Stop serving, give the stores the shapes the pre-01L build wrote, and convert them
        with the installed `admin authority-store` then `admin run-store` steps.

        SIMULATED: the older stores. Like the conversion suites, this drops the
        tables the old schemas lacked (Authority `work_run_history` and
        `work_run_state`, schema 9; Run store `run_lineage`, schema 18) and
        sets the store times before the settled status that the stopped build
        wrote. The conversion, its verification and cutover are the installed ones.
        """
        import os
        import sqlite3
        import time
        from contextlib import closing
        from pathlib import Path
        from baton_v12.job_manager import JobStore
        from tests.job_manager import fixtures
        owned, sel = case.owned, case.selector
        settled = Path(case.root, '02I-settled-status.json')
        settled.write_text(self.router('status', '--instance', sel, '--json', '--archive', 'all'))
        held['composed'].close()
        held['composed'] = None
        held['jobs'].close()
        # Job 015: schema 11's revision table is not in a schema-9 store either.
        for place, dropped, version in ((owned['authority_store'], ('work_run_history', 'work_run_state', 'work_objective_revision'), '9'),
                                        (owned['job_store'], ('run_lineage',), '18')):
            with closing(sqlite3.connect(place, isolation_level=None)) as connection:
                connection.execute('PRAGMA journal_mode = DELETE')
                for table in dropped:
                    connection.execute('DROP TABLE ' + table)
                connection.execute("UPDATE meta SET value=? WHERE key='schema_version'", (version,))
            past = time.time() - 60
            os.utime(place, (past, past))
        os.utime(settled, None)
        steps = {}
        for noun in ('authority-store', 'run-store'):
            for step in ('convert', 'verify', 'cutover'):
                argv = ['admin', noun, '--instance', sel, step] + (['--settled-status', str(settled)] if step == 'convert' else [])
                # `admin authority-store` answers its record as JSON; `admin run-store` reports in text.
                steps[noun, step] = self.answer(*argv) if noun == 'authority-store' else self.router(*argv)
        # Job 015: then upgrade-runtime's in-place Authority step (10 -> 11),
        # as the installed upgrade takes it after cutover.
        from baton_v12.authority import Authority
        self.assertEqual(Authority.upgrade_store_in_place(owned['authority_store'], expected_authority_uuid=owned['authority_uuid']), (10, 11))
        held['jobs'] = JobStore.open(owned['job_store'], authority_uuid=owned['authority_uuid'], incarnation='serving-2', clock=lambda: fixtures.NOW)
        self.addCleanup(held['jobs'].close)
        case.adopted(held)
        return steps

    def test_the_00H_flow_on_the_installed_nouns(self):
        from baton_v12.job_manager import scheduler, work_dependencies, worker_inbox
        from baton_v12.worker_manager import review_cycles
        case, held, first, failed = dispatch.ReplaceRunCommand.failed_run(self, reviewed=True)
        # Deterministic checkpoint-profile boundary, as in JoinedDispatch.
        case.profile_seam.head_of = lambda path: case.profile_seam.held[case.profile_seam.current_revision]['head']
        sel = case.selector
        work, dependent, held_run = case.captures[1]['work_id'], case.captures[0]['work_id'], case.job

        # 0. CONVERSION. The held Run was written by the build before 01L; its
        # stores are converted and cut over by the installed steps. Every
        # identity, every receipt and the Run history the current owners wrote
        # are what the conversion reconstructs from the old stores' receipts.
        works = sorted(capture['work_id'] for capture in case.captures)
        before = self.identities(case.owned, works)
        written = {place: self.contents(case.owned[place]) for place in ('authority_store', 'job_store')}
        lineage = held['jobs'].run_lineage()
        steps = self.converted(case, held)
        self.assertEqual(steps['authority-store', 'cutover']['state'], 'cut-over')
        self.assertIn('cut over', steps['run-store', 'cutover'])
        self.assertEqual(self.identities(case.owned, works), before)
        # Every row of every table, rowids included, is what the current owners
        # wrote -- the Authority's Run history too. The one addition is the Run
        # store's `run_lineage`: retained conversion references, which every
        # read re-derives from the original receipts and refuses if they differ.
        for place, (rows, meta) in written.items():
            now, now_meta = self.contents(case.owned[place])
            added = {'job_store': {'run_lineage'}}.get(place, set())
            self.assertEqual({table: value for table, value in now.items() if table not in added},
                             {table: value for table, value in rows.items() if table not in added}, place)
            self.assertEqual(now_meta['schema_version'], meta['schema_version'])
        self.assertEqual(held['jobs'].run_lineage(), lineage)
        # The original selection replays to its original receipt on the converted stores.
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
                   '--reason', 'Fresh Run of the unchanged objective', '--tier', '2')
        binding = self.answer(*replace)
        successor = binding['run_id']
        # 05C (SCH-3c): the owner's tier for the successor is journalled for the Job.
        from baton_v12.job_manager import cost_tier
        self.assertEqual(binding['tier'], 2)
        self.assertEqual(cost_tier.owner_tier(held['jobs'], work)['origin'], 'job replace-run')
        self.assertEqual(binding['predecessor'], held_run)
        evidence = prior_review['evidence']
        self.assertEqual(binding['retained'], dict(head=evidence['head'], tree=evidence['tree'], producing_attempt=self.producer))
        self.assertEqual(self.answer(*replace), binding)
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
