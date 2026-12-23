"""Job 015: parked `job create` (one, or many with --from) and `job revise`.

Real Authority, Run and control stores of a connected fixture instance; no
provider, Docker or live call. Nomination runs through the owning start-work
parser exactly as `job schedule J` dispatches it.
"""
import contextlib
import io
import json
import os
import shlex
import unittest
from pathlib import Path
from uuid import UUID, uuid4

from baton_v12.authority import Authority, Refusal, objective_revision
from unittest import mock

from baton_v12.contracts import ContractRefusal, digest_of_bytes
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
        self.assertIn(job_capture_command._schedule(receipt['display_id'], self.selector), out)  # 080: built once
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
                # 05Q (owner ruling 2026-12-16): the whole request is matched before the Authority act, and the
                # refusal says which argument differs.
                with self.assertRaisesRegex(command_errors.CommandRefusal, 'is already bound to `job create` with other '
                                            'arguments: ' + changed[0] + r" \(recorded '.*', this command names '"
                                            + changed[1] + r"'\)"):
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
        for argv, said in ((('--tier', '-1'), 'name a non-negative integer'), (('--fit', 'Bad Kind'), '--fit tui-column')):
            with self.subTest(argv=argv):
                with self.assertRaisesRegex(command_errors.CommandRefusal, said):
                    self.create('--title', 'T', '--objective', 'O', '--request-id', request_id(), *argv)

    def test_a_tier_under_a_stale_pool_generation_is_refused_before_the_job_is_captured(self):
        """05Q review r3: --tier is validated against the one scale it is
        recorded under BEFORE the Job is touched; a pool generation that
        froze another scale refuses with the refresh command, and neither
        the Job nor a tier record exists afterwards."""
        from baton_v12.job_manager import cost_tier, scheduler
        store, _ = self.rows()
        one = {"worker_id": "impl-1", "lane": "implementation", "participant": "baton.impl-1", "profile_name": "reference",
               "profile_digest": "sha256:" + "0" * 64, "eligible_kinds": ["implementation"], "cost_tier": 4}
        scheduler.activate_pool(store, {"schema": scheduler.POOL_SCHEMA, "variant": "primary",
                                        "separation_class": "provider-diverse", "workers": [one]},
                                {"baton.impl-1": "principal:impl-1"})
        store.close()
        before = self.works()
        with self.assertRaises(command_errors.CommandRefusal) as refused:
            self.create('--title', 'Tiered', '--objective', 'Start strong', '--tier', '3', '--request-id', request_id())
        said = str(refused.exception)
        self.assertIn("--tier cannot be recorded yet: the active pool generation was activated under a build before model "
                      "catalog versions", said)
        self.assertIn("`baton-v12-stack pool refresh --instance ", said)
        self.assertIn("nothing was recorded", said)
        self.assertEqual(self.works(), before)
        store, _ = self.rows()
        self.assertEqual(cost_tier._records(store, cost_tier.KIND_JOB, None), [])
        # Without --tier the same create is untouched by the stale generation.
        self.create('--title', 'Plain', '--objective', 'No tier', '--request-id', request_id())
        self.assertEqual(len(self.works()), len(before) + 1)

    def stale_generation(self):
        """A pool generation activated before 05Q: it froze no catalog."""
        from baton_v12.job_manager import scheduler
        store, _ = self.rows()
        one = {"worker_id": "impl-1", "lane": "implementation", "participant": "baton.impl-1", "profile_name": "reference",
               "profile_digest": "sha256:" + "0" * 64, "eligible_kinds": ["implementation"], "cost_tier": 4}
        scheduler.activate_pool(store, {"schema": scheduler.POOL_SCHEMA, "variant": "primary",
                                        "separation_class": "provider-diverse", "workers": [one]},
                                {"baton.impl-1": "principal:impl-1"})
        generation = scheduler.active_generation(store)["generation"]
        store.close()
        return generation

    def test_a_completed_tier_request_replays_before_the_current_catalog_is_checked(self):
        """05Q review r4 (owner blocker 2): `job create` and `job revise`
        authenticate, then read the request's own tier record, and only a
        request not yet recorded is checked against today's scale. A pool
        generation gone stale since refuses no replay; each replays the
        tier it recorded, and another tier under the same id refuses.
        (084T: the catalog places no tier; the tiers a map serves are
        `tests.job_manager.test_cost_tier`'s.)"""
        from baton_v12.job_manager import cost_tier
        create = ('--title', 'Tiered', '--objective', 'Start at five', '--tier', '5', '--request-id', request_id(), '--json')
        first = json.loads(self.create(*create)[0])
        self.assertEqual(first['tier'], 5)
        revise = ('--tier', '2', '--request-id', request_id())
        revised = self.revise(first['work_id'], *revise)
        self.assertEqual(revised['tier'], 2)
        # The active pool generation moves on to one that froze another scale.
        before = self.works()
        self.assertEqual(json.loads(self.create(*create)[0]), first)
        self.assertEqual(self.revise(first['work_id'], *revise), revised)
        self.stale_generation()
        with self.assertRaisesRegex(command_errors.CommandRefusal, '--tier cannot be recorded yet'):
            self.create('--title', 'New', '--objective', 'A new request is still checked', '--tier', '2',
                        '--request-id', request_id())
        self.assertEqual(json.loads(self.create(*create)[0]), first)
        self.assertEqual(self.revise(first['work_id'], *revise), revised)
        self.assertEqual(self.works(), before)
        store, _ = self.rows()
        self.assertEqual([(one['tier'], one['origin']) for one in cost_tier._work_records(store, cost_tier.KIND_JOB,
                                                                                         first['work_id'])],
                         [(5, 'job create'), (2, 'job revise')])
        store.close()
        # The same id with another tier refuses, changing nothing.
        other = list(create)
        other[other.index('--tier') + 1] = '3'
        with self.assertRaises(command_errors.CommandRefusal) as refused:
            self.create(*other)
        self.assertIn('is already bound to `job create` with other arguments: --tier (recorded 5, this command names 3)',
                      str(refused.exception))
        self.assertIn('nothing was recorded', str(refused.exception))
        self.assertEqual(self.works(), before)

    def tier_records(self, work):
        from baton_v12.job_manager import cost_tier
        store, _ = self.rows()
        try:
            return ([(one['tier'], one['origin']) for one in cost_tier._work_records(store, cost_tier.KIND_JOB, work)],
                    cost_tier.fit_of(store, work))
        finally:
            store.close()

    def journal(self):
        """Every operation id the Run store's journal holds."""
        from baton_v12.records import read_rows
        store, _ = self.rows()
        try:
            return sorted(row[0] for row in read_rows(store._connection, 'operations', columns=('operation_id',)))
        finally:
            store.close()

    def bound(self, request):
        """The Authority's binding of a request id (None when it holds none)."""
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            return authority.operation_result('owner-request:' + request)

    def test_an_unserved_tier_refuses_with_the_set_tier_command_as_data(self):
        """R144 (review r2 #9): a --tier the tier map in force does not serve refuses with `pool set-tier` as an exit
        the CLI prints whole, never only in the message."""
        from baton_v12 import exits
        from baton_v12.job_manager import cost_tier
        real = cost_tier.owner_scale
        with mock.patch.object(cost_tier, 'owner_scale', side_effect=lambda *a, **k: dict(real(*a, **k), tiers=[1, 2])):
            with self.assertRaises(command_errors.CommandRefusal) as refused:
                self.create('--title', 'Tiered', '--objective', 'Unserved', '--tier', '3', '--request-id', request_id())
        self.assertIn('--tier 3 is a tier no provider', str(refused.exception))
        (held,) = exits.exits_of(refused.exception)
        self.assertEqual(held['command'][1:5], ['pool', 'set-tier', '<provider>', '3'])
        lines = command_errors.exit_lines(refused.exception)
        self.assertIn(shlex.join(held['command']), lines[-1])

    def refusal(self, call, *argv):
        with self.assertRaises(command_errors.CommandRefusal) as refused:
            call(*argv)
        self.assertIn('nothing was recorded', str(refused.exception))
        return str(refused.exception)

    def test_a_completed_untiered_create_refuses_a_replay_that_adds_a_tier_or_a_kind(self):
        """Owner ruling R1 (05Q review r5, blocker B): whether --tier is
        present is part of the request. A create that completed without one
        does not gain an owner tier (or a kind) by being repeated with it."""
        create = ('--title', 'Plain', '--objective', 'No tier asked', '--request-id', request_id(), '--json')
        first = json.loads(self.create(*create)[0])
        before, journal = self.works(), self.journal()
        for added, said in ((('--tier', '2'), ['--tier (not named when recorded, this command names 2)']),
                            (('--fit', 'docs'), ["--fit (not named when recorded, this command names 'docs')"]),
                            (('--tier', '2', '--fit', 'docs'), ["--tier (not named when recorded, this command names 2); "
                                                                "--fit (not named when recorded, this command names 'docs')"])):
            with self.subTest(added=added):
                refused = self.refusal(self.create, *create, *added)
                self.assertIn('is already bound to `job create` with other arguments: ' + said[0], refused)
                self.assertIn('or use a fresh --request-id (e.g. "$(uuidgen)") for this one', refused)
        self.assertEqual(self.tier_records(first['work_id']), ([], None))
        self.assertEqual((self.works(), self.journal()), (before, journal))
        self.assertEqual(json.loads(self.create(*create)[0]), first)

    def test_a_completed_tiered_create_refuses_a_replay_that_drops_or_changes_its_tier_or_kind(self):
        """Owner ruling R1, the opposite toggle: a create that recorded
        --tier 2 --fit docs replays only with both, exactly."""
        create = ['--title', 'Tiered', '--objective', 'Tier and kind asked', '--request-id', request_id(), '--json']
        asked = ['--tier', '2', '--fit', 'docs']
        first = json.loads(self.create(*create, *asked)[0])
        self.assertEqual((first['tier'], first['fit']), (2, 'docs'))
        journal = self.journal()
        for given, said in (([], "--tier (recorded 2, this command omits it); --fit (recorded 'docs', this command omits it)"),
                            (['--tier', '2'], "arguments: --fit (recorded 'docs', this command omits it)"),
                            (['--fit', 'docs'], 'arguments: --tier (recorded 2, this command omits it)'),
                            (['--tier', '2', '--fit', 'other'], "arguments: --fit (recorded 'docs', this command names 'other')"),
                            (['--tier', '1', '--fit', 'docs'], 'arguments: --tier (recorded 2, this command names 1)')):
            with self.subTest(given=given):
                self.assertIn(said, self.refusal(self.create, *create, *given))
        self.assertEqual(self.tier_records(first['work_id']), ([(2, 'job create')], 'docs'))
        self.assertEqual(self.journal(), journal)
        self.assertEqual(json.loads(self.create(*create, *asked)[0]), first)

    def test_a_completed_textual_revision_refuses_a_replay_that_adds_a_tier(self):
        """Owner ruling R1, `job revise`: a title revision the Authority
        committed under this request id named no tier; repeating it with one
        must not add an owner tier to the Job."""
        work = self.captures[0]['work_id']
        revise = ('--title', 'Renamed once', '--request-id', request_id())
        first = self.revise(work, *revise)
        for added, said in ((('--tier', '3'), '--tier (not named when recorded, this command names 3)'),
                            (('--fit', 'docs'), "--fit (not named when recorded, this command names 'docs')")):
            with self.subTest(added=added):
                self.assertIn('is already bound to `job revise` with other arguments: ' + said,
                              self.refusal(self.revise, work, *revise, *added))
        # Nor by dropping the title: the request revised a text, and a tier-only command is another request.
        self.assertIn("with other arguments: --title (recorded 'Renamed once', this command omits it); "
                      "--tier (not named when recorded, this command names 3)", self.refusal(self.revise, work, *revise[2:], '--tier', '3'))
        self.assertEqual(self.tier_records(work), ([], None))
        self.assertEqual(self.revise(work, *revise), first)

    def test_a_completed_tiered_revision_refuses_a_replay_that_drops_its_tier(self):
        """Owner ruling R1, `job revise`, the opposite toggle: textual and
        tier/kind-only revisions replay only with the tier and kind they
        recorded."""
        work = self.captures[0]['work_id']
        textual = ('--title', 'Renamed with a tier', '--request-id', request_id())
        first = self.revise(work, *textual, '--tier', '3')
        self.assertEqual(first['tier'], 3)
        for given, said in (((), '--tier (recorded 3, this command omits it)'),
                            (('--tier', '2'), '--tier (recorded 3, this command names 2)'),
                            (('--tier', '3', '--fit', 'docs'), "--fit (not named when recorded, this command names 'docs')")):
            with self.subTest(given=given):
                self.assertIn('is already bound to `job revise` with other arguments: ' + said,
                              self.refusal(self.revise, work, *textual, *given))
        self.assertIn("with other arguments: --title (recorded 'Renamed with a tier', this command omits it)",
                      self.refusal(self.revise, work, *textual[2:], '--tier', '3'))
        self.assertEqual(self.revise(work, *textual, '--tier', '3'), first)
        only = ('--request-id', request_id())
        second = self.revise(work, *only, '--tier', '2', '--fit', 'docs')
        for given, said in ((('--tier', '2'), "--fit (recorded 'docs', this command omits it)"),
                            (('--fit', 'docs'), '--tier (recorded 2, this command omits it)'),
                            (('--tier', '1', '--fit', 'docs'), '--tier (recorded 2, this command names 1)')):
            with self.subTest(given=given):
                self.assertIn('is already bound to `job revise` with other arguments: ' + said,
                              self.refusal(self.revise, work, *only, *given))
        before = self.works()
        self.assertIn("with other arguments: --title (not named when recorded, this command names 'Added to a tier-only request')",
                      self.refusal(self.revise, work, *only, '--tier', '2', '--fit', 'docs', '--title', 'Added to a tier-only request'))
        self.assertEqual(self.works(), before)
        self.assertEqual(self.revise(work, *only, '--tier', '2', '--fit', 'docs'), second)
        self.assertEqual(self.tier_records(work), ([(3, 'job revise'), (2, 'job revise')], 'docs'))

    def test_an_exact_retry_of_a_completed_revision_or_create_returns_its_receipt_after_the_job_was_scheduled(self):
        """Owner ruling R1 (05Q review r5, blocker C): the identity match
        comes before any current-state check. A tier-only revision and a
        textual one replay their receipts after the Job was scheduled (no
        longer parked), as does a create of another Job; a NEW revision is
        still refused, and the same id with other arguments refuses as
        different arguments."""
        create = ('--title', 'Selected B', '--objective', 'To be scheduled', '--tier', '2', '--request-id', request_id(),
                  '--json')
        created = json.loads(self.create(*create)[0])
        work = self.captures[1]['work_id']
        only = ('--tier', '2', '--fit', 'docs', '--request-id', request_id())
        tiered = self.revise(work, *only)
        self.assertEqual((tiered['tier'], tiered['fit']), (2, 'docs'))
        textual = ('--objective', 'Revised before scheduling', '--tier', '3', '--request-id', request_id())
        revised = self.revise(work, *textual)
        self.start()
        self.assertEqual(self.revise(work, *only), tiered)
        self.assertEqual(self.revise(work, *textual), revised)
        self.assertEqual(json.loads(self.create(*create)[0]), created)
        with self.assertRaisesRegex(Refusal, 'is not a parked Job, and its tier and kind are revised only while parked'):
            self.revise(work, '--tier', '1', '--request-id', request_id())
        self.assertIn('--tier (recorded 2, this command names 1)',
                      self.refusal(self.revise, work, '--tier', '1', '--fit', 'docs', *only[4:]))
        self.assertEqual(self.tier_records(work), ([(2, 'job revise'), (3, 'job revise')], 'docs'))

    def test_a_completed_create_replays_after_its_own_job_was_scheduled(self):
        """Review r6 (suggestion): the Job scheduled here is THE ONE THIS
        REQUEST CREATED. Its exact retry returns the original receipt -- the
        capture as it was recorded, its tier and kind -- although the Job is
        no longer parked and its Run is selected; nothing is journalled."""
        create = ('--title', 'Created then scheduled', '--objective', 'Replay me after my Run was nominated', '--tier', '2',
                  '--fit', 'docs', '--request-id', request_id(), '--json')
        created = json.loads(self.create(*create)[0])
        self.start(work=created['work_id'], task='Created then scheduled')
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertIsNotNone(authority.work_selection(created['work_id']))
        works, journal = self.works(), self.journal()
        self.assertEqual(json.loads(self.create(*create)[0]), created)
        self.assertTrue(self.create(*create[:-1])[0].startswith('replayed parked Job ' + created['display_id']))
        self.assertEqual((self.works(), self.journal()), (works, journal))

    def test_a_create_reusing_a_revisions_request_id_refuses_and_journals_nothing(self):
        """Owner ruling 2026-12-16 (05Q review r6, blocker 1): ONE REQUEST
        ID, ONE COMPLETE REQUEST. The Authority is asked what the id is
        before anything is journalled, so a tiered `job create` under the id
        of a completed text-only revision refuses with nothing written --
        no request, tier or kind record -- and the revision still replays.
        The same for a revision an EARLIER BUILD journalled (made here
        through the Authority's own act, which is all such a build wrote)."""
        work = self.captures[0]['work_id']

        def earlier_build(request):
            with Authority.open(self.owned['authority_store']) as authority:
                return authority.revise_work(self.owner, work=work, operation_id=request, display_name='Renamed by an earlier build')
        for build, title, revise, said in (
                ('this', 'Renamed once', lambda request: self.revise(work, '--title', 'Renamed once', '--request-id', request),
                 'is already bound to `job revise`, and this command is `job create`; one request id names one request'),
                ('earlier', 'Renamed by an earlier build', earlier_build,
                 'was already used by another command (it journalled work-objective-revise), and this command is `job create`')):
            with self.subTest(build=build):
                request = request_id()
                first = revise(request)
                works, journal, bound = self.works(), self.journal(), self.bound(request)
                self.assertEqual(bound is None, build == 'earlier')
                for tiered in (('--tier', '2'), ('--tier', '2', '--fit', 'docs'), ()):
                    refused = self.refusal(self.create, '--title', 'Reuses a revision id', '--objective', 'Must not be created',
                                           '--request-id', request, *tiered)
                    self.assertIn(said, refused)
                    self.assertIn('Repeat that command as first given to replay its result, or use a fresh --request-id', refused)
                self.assertEqual((self.works(), self.journal(), self.bound(request)), (works, journal, bound))
                self.assertEqual(self.revise(work, '--title', title, '--request-id', request), first)
        self.assertEqual(self.tier_records(work), ([], None))

    def test_a_create_replays_only_with_the_project_it_named_or_left_to_the_default(self):
        """Owner ruling 2026-12-16 (05Q review r6, blocker 2): an OMITTED
        argument is part of the request. A create that named --project does
        not replay without it, and one that left the project to the default
        does not replay with it named, though both resolve to one project."""
        plain = lambda *argv: self.run_command(job_capture_command.create_main, list(argv))
        named = ('--title', 'Project named', '--objective', 'Its project was named', '--request-id', request_id(), '--json')
        first = json.loads(self.create(*named)[0])
        self.assertIn("is already bound to `job create` with other arguments: --project (recorded '" + self.creation_project
                      + "', this command omits it)", self.refusal(plain, *named))
        default = ('--title', 'Project defaulted', '--objective', 'Its project was the default', '--request-id', request_id(),
                   '--json')
        second = json.loads(plain(*default)[0])
        self.assertEqual(second['project_uuid'], first['project_uuid'])
        works, journal = self.works(), self.journal()
        self.assertIn("with other arguments: --project (not named when recorded, this command names '" + self.creation_project
                      + "')", self.refusal(self.create, *default))
        self.assertEqual(json.loads(self.create(*named)[0]), first)
        self.assertEqual(json.loads(plain(*default)[0]), second)
        self.assertEqual((self.works(), self.journal()), (works, journal))

    def interleaved(self, outer, inner):
        """Two concurrent `job create` commands, made deterministic: `inner`
        runs to completion at the moment `outer` has asked the Authority
        about its request id (new) and is checking current state -- its
        project selection -- before it acts. Returns `inner`'s receipt and
        `outer`'s refusal."""
        real, started, done = job_capture_command.select_project, [], []

        def selecting(*operands):
            if not started:
                started.append(True)
                done.append(json.loads(self.create(*inner)[0]))
            return real(*operands)
        with mock.patch.object(job_capture_command, 'select_project', side_effect=selecting):
            refused = self.refusal(self.create, *outer)
        self.assertEqual(len(done), 1)
        return done[0], refused

    def test_of_two_different_creates_under_one_request_id_only_one_succeeds(self):
        """Owner ruling 2026-12-16 (05Q review r6, blocker 2): a new id binds
        its FULL argument set atomically, so a plain and a tiered create
        racing under one id cannot both succeed. The loser is refused in the
        Authority transaction that would have bound it and has written
        nothing: no tier, no kind, no second Job."""
        plain = ('--title', 'Raced', '--objective', 'One id, two requests', '--request-id', request_id(), '--json')
        tiered = plain + ('--tier', '2', '--fit', 'docs')
        before = self.works()
        won, refused = self.interleaved(tiered, plain)
        self.assertIn("is already bound to `job create` with other arguments: --tier (not named when recorded, this command "
                      "names 2); --fit (not named when recorded, this command names 'docs')", refused)
        self.assertEqual(self.works() - before, {won['work_id']})
        self.assertEqual((self.tier_records(won['work_id']), 'tier' in won), (([], None), False))
        self.assertEqual(json.loads(self.create(*plain)[0]), won)
        # The other order, under another id: the tiered one wins and the plain one is refused.
        plain = ('--title', 'Raced again', '--objective', 'One id, two requests', '--request-id', request_id(), '--json')
        tiered = plain + ('--tier', '2', '--fit', 'docs')
        before = self.works()
        won, refused = self.interleaved(plain, tiered)
        self.assertIn("with other arguments: --tier (recorded 2, this command omits it); --fit (recorded 'docs', this command "
                      "omits it)", refused)
        self.assertEqual(self.works() - before, {won['work_id']})
        self.assertEqual((self.tier_records(won['work_id']), won['tier'], won['fit']), (([(2, 'job create')], 'docs'), 2, 'docs'))
        self.assertEqual(json.loads(self.create(*tiered)[0]), won)

    def test_requests_an_earlier_build_journalled_are_matched_by_what_it_recorded(self):
        """A build before request bindings journalled a create as its
        capture, a revision as its Authority act and a tier/kind as Job-store
        records under the request id, and nothing else. Such a request still
        replays exactly, refuses other arguments or another command, and is
        never bound afterwards. (`self.captures` are such captures: made by
        the Authority's own act; the tier record is written as that build
        wrote it.)"""
        from baton_v12.job_manager import cost_tier
        from tests.tools.test_parked_work_nomination import CAPTURE_OPERATIONS
        request, capture = CAPTURE_OPERATIONS['A'], self.captures[0]
        create = ('--title', 'A', '--objective', 'Implement objective A', '--label', 'backlog', '--request-id', request, '--json')
        works, journal = self.works(), self.journal()
        self.assertEqual(json.loads(self.create(*create)[0]), capture)
        # Whether --project was named was not recorded: only another project differs.
        self.assertEqual(json.loads(self.run_command(job_capture_command.create_main, list(create))[0]), capture)
        for changed, said in ((create + ('--tier', '2'), '--tier (not named when recorded, this command names 2)'),
                              (('--title', 'Another') + create[2:], "--title (recorded 'A', this command names 'Another')"),
                              (create[:4] + create[6:], "--label (recorded [backlog], this command names [])")):
            with self.subTest(said=said):
                self.assertIn('is already bound to `job create` by an earlier build with other arguments: ' + said,
                              self.refusal(self.create, *changed))
        self.assertIn('was already used by another command (it journalled work-capture), and this command is `job revise`',
                      self.refusal(self.revise, capture['work_id'], '--tier', '2', '--request-id', request))
        self.assertEqual((self.works(), self.journal(), self.bound(request)), (works, journal, None))
        # A tier/kind-only revision of an earlier build: its record is the whole request.
        work, request = self.captures[1]['work_id'], request_id()
        store, _ = self.rows()
        cost_tier.record_owner_tier(store, work_id=work, tier=2, request_id=request, origin='job revise')
        store.close()
        self.start()
        revise = ('--tier', '2', '--request-id', request)
        self.assertEqual(self.revise(work, *revise)['tier'], 2)
        for changed, said in ((revise + ('--fit', 'docs'), "--fit (not named when recorded, this command names 'docs')"),
                              (revise + ('--title', 'Added'), "--title (not named when recorded, this command names 'Added')"),
                              (('--tier', '3') + revise[2:], '--tier (recorded 2, this command names 3)')):
            with self.subTest(said=said):
                self.assertIn('is already bound to `job revise` by an earlier build with other arguments: ' + said,
                              self.refusal(self.revise, work, *changed))
        self.assertIn('is already bound to `job revise` by an earlier build, and this command is `job create`',
                      self.refusal(self.create, '--title', 'Reuses a tier id', '--objective', 'x', '--request-id', request))
        self.assertIsNone(self.bound(request))

    def test_a_tier_named_after_pool_refresh_is_accepted_while_the_stale_generation_is_still_active(self):
        """05Q review r4, decision (a): once the configured pool was
        refreshed, `--tier` is accepted without a restart and the receipt
        says its Runs wait for that pool's activation. SIMULATED: the
        configured pool's validated scale (`pool.configured_scale`; the real
        read is exercised in tests.tools.test_pool_apply) -- this fixture
        instance configures no worker."""
        from baton_v12.job_manager import cost_tier, model_catalog
        from tools import pool
        active = self.stale_generation()
        pending = {"generation": active + 1, "configured": active + 1, "refreshed": True,
                   "catalog": model_catalog.frozen(model_catalog.load(), self.state)}
        with mock.patch.object(pool, 'configured_scale', return_value=pending) as read:
            said, _ = self.create('--title', 'Tiered', '--objective', 'Start strong', '--tier', '3',
                                  '--request-id', request_id(), '--json')
            receipt = json.loads(said)
            text, _ = self.create('--title', 'Other', '--objective', 'Start strong too', '--tier', '2',
                                  '--request-id', request_id())
        self.assertTrue(read.called)
        self.assertEqual((receipt['tier'], receipt['tier_awaits_pool_generation']), (3, active + 1))
        self.assertIn('starting cost tier 2 (recorded for the refreshed pool generation ' + str(active + 1)
                      + ': its Runs start once the next stack start activates it)', text)
        store, _ = self.rows()
        held = cost_tier._work_records(store, cost_tier.KIND_JOB, receipt['work_id'])[-1]
        self.assertEqual((held['tier'], held['catalog_version'], held['awaits_generation']), (3, 2, active + 1))
        self.assertEqual(cost_tier.awaited(store, receipt['work_id'])['active_generation'], active)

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
        with self.assertRaisesRegex(command_errors.CommandRefusal, r"is already bound to `job revise` with other arguments: "
                                    r"--objective \(recorded 'Sharper objective', this command names 'Something else'\)"):
            self.revise(work, '--objective', 'Something else', '--request-id', request)
        renamed = self.revise(original['display_id'], '--title', 'B renamed', '--request-id', request_id())
        self.assertEqual((renamed['revision'], renamed['display_name'], renamed['objective']), (3, 'B renamed', 'Sharper objective'))
        current, history, row = self.capture(work)
        self.assertEqual(current, dict(original, display_name='B renamed', objective='Sharper objective', objective_revision=3))
        # 08B: the current revision carries its full text, each earlier one its digest and size.
        self.assertEqual([(entry['revision'], entry['display_name'], entry.get('objective'), entry.get('objective_chars'))
                          for entry in history],
                         [(1, 'B', None, len(original['objective'])), (2, 'B', None, len('Sharper objective')),
                          (3, 'B renamed', 'Sharper objective', None)])
        self.assertEqual(history[0]['objective_sha256'], digest_of_bytes(original['objective'].encode('utf-8')))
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

    def test_a_32_kib_brief_is_created_revised_scheduled_and_published_as_its_summary(self):
        """08B (owner 2026-12-20): an objective of up to 32768 characters is a Job's whole brief -- created,
        revised and scheduled with its full text (the worker's task carries it) -- one character more
        refuses at create and at revise with the bound and the fix, and the published status document
        carries its first lines and length, not the text."""
        from baton_v12.job_manager import job_archive, templates
        brief = ('Team brief line one.\nSecond line: the scope.\n' + 'y' * 90 + '\n') * 300
        brief = brief[:templates.MAX_STATEMENT - 1] + 'Z'
        over = 'w' * (templates.MAX_STATEMENT + 1)
        with self.assertRaisesRegex(Refusal, 'a Job objective is at most 32768 characters and this is 32769; shorten it'):
            self.create('--title', 'Too long', '--objective', over, '--request-id', request_id())
        receipt = json.loads(self.create('--title', 'Full brief', '--objective', brief, '--request-id', request_id(), '--json')[0])
        work = receipt['work_id']
        self.assertEqual(self.capture(work)[0]['objective'], brief)
        with self.assertRaisesRegex(Refusal, 'a Job objective is at most 32768 characters and this is 32769'):
            self.revise(work, '--objective', over, '--request-id', request_id())
        revised = brief[:-1] + 'Q'
        self.assertEqual(self.revise(work, '--objective', revised, '--request-id', request_id())['revision'], 2)
        self.start(work=work)
        store, _ = self.rows()
        self.assertEqual(creation.resolution_of(store, self.job)['task']['statement'], revised)
        # The worker's task is composed with the whole statement.
        from tools import job_task
        resolution = creation.resolution_of(store, self.job)
        composed = job_task.instructions_for(dict(job_id=self.job, work_id=work, statement=revised, acceptance=resolution['acceptance'],
                                                      scope=dict(resolution['scope']), template_version=resolution['template']['version']))
        self.assertTrue(composed.startswith(revised + '\n'))
        # Every bounded member at its bound, 4 UTF-8 bytes a character, composes; past the composer's own
        # bound it refuses as integrity/limit (before 08B that refusal raised AssertionError: no such pair).
        widest = dict(job_id=self.job, work_id=work, statement='\U0001F600' * templates.MAX_STATEMENT,
                      acceptance=['\U0001F600' * (templates.ACCEPTANCE_LIMIT - 3) + str(n).zfill(3) for n in range(templates.MAX_ACCEPTANCE)],
                      scope=dict(work=['v12'], tests=[]), template_version=resolution['template']['version'])
        self.assertLessEqual(len(job_task.instructions_for(widest).encode('utf-8')), job_task.MAX_INSTRUCTIONS)
        with mock.patch.object(job_task, 'MAX_INSTRUCTIONS', 1024), self.assertRaises(ContractRefusal) as caught:
            job_task.instructions_for(widest)
        self.assertEqual((caught.exception.category, caught.exception.code), ('integrity', 'limit'))
        document = reading.read_status(self.owned['job_store'], authority_uuid=self.owned['authority_uuid'],
                                       incarnation='observer', clock=lambda: '2026-12-15T00:00:00.000Z',
                                       authority_store=self.owned['authority_store'])
        place = Path(self.root, 'status.json')
        live, _ = job_archive.publish(place, document)
        # Each published copy is the summary, holding the brief's second line once; the brief holds it 300 times.
        self.assertLess(place.read_bytes().count(b'Second line: the scope.'), 50, 'no full brief is published')
        found = next(one for one in live['works'] if one['work_id'] == work)
        summary = 'Team brief line one.\nSecond line: the scope.\n' + 'y' * 90 + '\n(first lines of 32768 characters; full text: job status J)'
        self.assertEqual((found['objective'], found['objective_length']), (summary, templates.MAX_STATEMENT))
        self.assertEqual(found['capture']['objective_length'], templates.MAX_STATEMENT)
        self.assertIn('Objective: ' + summary, work_views.view(live, found)['details'])
        # The live `status --json` read prints the same summary (review r1 item 7).
        from tools import stack
        printed = io.StringIO()
        stack.status(self.root, stream=printed, reader=lambda: document, as_json=True)
        self.assertEqual(next(one for one in json.loads(printed.getvalue())['works'] if one['work_id'] == work)['objective'], summary)
        # The TUI Details read the full text of the selected Job from the Authority.
        from tools import instance, job_status
        self.assertEqual(job_status.read_objective(instance.settings(instance.read(self.selector)), work),
                         dict(work_id=work, title='Full brief', objective=revised, objective_revision=2))
        # A short objective publishes byte-identically.
        sibling = next(one for one in live['works'] if one['work_id'] == self.captures[0]['work_id'])
        self.assertEqual(sibling['objective'], self.captures[0]['objective'])
        self.assertNotIn('objective_length', sibling)
        # `job status J` keeps the full current text.
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(work_command.main(['show', '--instance', self.selector, '--work', receipt['display_id']]), 0)
        shown = json.loads(out.getvalue())
        self.assertEqual((shown['capture']['objective'], shown['objective_history'][-1]['objective'], shown['text']['objective']),
                         (revised, revised, revised))
        self.assertEqual((shown['objective_history'][0]['objective_chars'], 'objective' in shown['objective_history'][0]),
                         (templates.MAX_STATEMENT, False))

    def test_a_job_created_with_its_first_run_shows_its_full_objective_and_publishes_its_summary(self):
        """08B review r1 items 8-9: a Job created with `job create --schedule` has no capture; its objective
        is its Run's statement, read by the one `work_views.job_text` for `job status J` and the TUI
        Details, and by the status read for the Jobs list (summarized when published)."""
        from baton_v12.job_manager import job_archive, templates
        from tools import instance, job_manager, job_status
        brief = 'Scheduled brief.\n' + 's' * (templates.MAX_STATEMENT - 17)
        said = io.StringIO()
        self.assertEqual(job_manager.main(self.argv(task='scheduled-brief', statement=brief), stream=said), 0, said.getvalue())
        work = json.loads(said.getvalue())['work_id']
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertIsNone(authority.work_capture(work))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(work_command.main(['show', '--instance', self.selector, '--work', work]), 0)
        self.assertEqual(json.loads(out.getvalue())['text'], dict(title='scheduled-brief', objective=brief, objective_revision=None))
        settings = instance.settings(instance.read(self.selector))
        self.assertEqual(job_status.read_objective(settings, work)['objective'], brief)
        found = next(one for one in job_status.read(settings)['works'] if one['work_id'] == work)
        self.assertEqual(found['objective'], brief)
        published = next(one for one in job_archive.published(dict(works=[found]))['works'])
        self.assertEqual((published['objective'], published['objective_length']),
                         ('Scheduled brief.\n' + 's' * 223 + '\n(first lines of 32768 characters; full text: job status J)', templates.MAX_STATEMENT))

    def test_nomination_binds_the_current_revision_and_revise_then_refuses(self):
        work = self.captures[1]['work_id']
        self.revise(work, '--objective', 'Revised before scheduling', '--request-id', request_id())
        receipt = self.start()
        self.assertEqual(receipt['job_id'], self.job)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selection = authority.work_selection(work)['selection']
        self.assertEqual((selection['objective_revision'], selection['objective']), (2, 'Revised before scheduling'))
        with self.assertRaisesRegex(Refusal, 'nominated Run executing objective revision 2, and a Job is revised only while parked'
                                    '.*run thread ruling ' + self.job + " --instance '<instance.json>'.*job create.*job close"):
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
                       "`baton-v12-stack job status " + display + " --instance '<instance.json>'`",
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
        with self.assertRaisesRegex(Refusal, 'is closed; a terminal Job keeps its text.*job create --instance .* --title'):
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
        self.assertEqual([(one['revision'], one.get('objective')) for one in history], [(1, None), (2, 'Sharper text')])
        # `job status J` shows the whole history: 08B, the current text in full, earlier ones as digest and size.
        out, _ = self.stack('job', 'status', shown, '--instance', self.selector)
        self.assertEqual([(one.get('objective'), one.get('objective_sha256'), one.get('objective_chars'))
                          for one in json.loads(out)['objective_history']],
                         [(None, digest_of_bytes(b'First text'), len('First text')), ('Sharper text', None, None)])
        # A Run identity is never a Job: J only.
        self.stack('job', 'revise', '--instance', self.selector, '--objective', 'x', '--request-id', request_id(), expected=2)

    start_argv = ParkedCreateAndRevise.start_argv
    start = ParkedCreateAndRevise.start

    def test_a_completed_revision_replays_through_the_router_though_the_selection_changed_under_the_dispatcher(self):
        """Owner ruling 2026-12-16 (05Q review r6, blocker 3): authentication
        and the request match come before any selection check, in the
        dispatcher too. The Job is scheduled BETWEEN the router's read of J
        and the act (a real nomination, run at that moment); the exact retry
        of a completed tier-only revision, and of a textual one, still
        returns its receipt. A NEW revision is refused by the selection."""
        from tools import item_selector
        work, shown = self.captures[1]['work_id'], self.captures[1]['display_id']
        revise = lambda *argv: ('job', 'revise', shown, '--instance', self.selector, *argv, '--json')
        tiered = revise('--tier', '2', '--request-id', request_id())
        textual = revise('--objective', 'Sharper before scheduling', '--request-id', request_id())
        first, second = json.loads(self.stack(*tiered)[0]), json.loads(self.stack(*textual)[0])
        read, nominated = item_selector.job, []

        def scheduled_meanwhile(authority, value):
            pin = read(authority, value)
            if not nominated:
                nominated.append(self.start())
            return pin
        with mock.patch.object(item_selector, 'job', side_effect=scheduled_meanwhile):
            self.assertEqual(json.loads(self.stack(*tiered)[0]), first)
        self.assertEqual(len(nominated), 1)
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertIsNotNone(authority.work_selection(work))
        self.assertEqual(json.loads(self.stack(*textual)[0]), second)
        _, said = self.stack(*revise('--tier', '1', '--request-id', request_id()), expected=1)
        self.assertIn('is not a parked Job, and its tier and kind are revised only while parked', said)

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
                            self.nomination_commit, '--job-scope', 'v12', '--acceptance', 'Independently reviewed',
                            '--template', 'implementation-review/1')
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

    def test_07U_job_schedule_names_its_template_and_a_bare_one_carries_the_served_ones(self):
        """07U (owner ruling 2026-12-19): `job schedule J` without --template refuses after its parser accepted it,
        before anything is retained, carrying the same command with each template the pool serves; that command
        schedules the Job."""
        receipt = self.installed_create('Template required', 'Named at scheduling')
        argv = ['job', 'schedule', receipt['display_id'], '--instance', self.selector, '--task', 'Template required',
                '--run-id', self.job, '--request-file', self.request_file, '--source-commit', self.nomination_commit,
                '--job-scope', 'v12', '--acceptance', 'Independently reviewed']
        _, err = self.stack(*argv, expected=2)
        # 084S: the refusal and the template it offers, whichever wording 084B2b's feasibility check gives the others.
        self.assertIn('`job schedule` names its job template with --template; there is no default.', err)
        self.assertIn('implementation-review/1', err)
        self.assertIn('nothing was created or scheduled', err)
        self.assertFalse(os.path.exists(self.request_file))
        # 084S: the exit naming implementation-review/1, whichever others 084B2b's check adds beside it.
        line = [one for one in err.splitlines() if one.startswith('Run exactly as shown: ')
                and one.endswith('--template implementation-review/1')][0]
        words = shlex.split(line[len('Run exactly as shown: '):])
        self.assertEqual(words[-2:], ['--template', 'implementation-review/1'])
        out, _ = self.stack(*words[1:])
        self.assertEqual(json.loads(out)['job_id'], self.job)

    def test_an_objective_past_the_bound_refuses_to_schedule_naming_job_revise(self):
        """08B review r2 (C-c): a Job whose objective is past `MAX_STATEMENT` (loaded from before 08B; here
        the bound is lowered instead) refuses `job schedule` before anything is retained, naming `job revise J`;
        once revised, the same schedule succeeds."""
        from baton_v12.job_manager import templates
        receipt = self.installed_create('Long loaded', 'x' * 80)
        argv = ['job', 'schedule', receipt['display_id'], '--instance', self.selector, '--task', 'Long loaded',
                '--run-id', self.job, '--request-file', self.request_file, '--source-commit', self.nomination_commit,
                '--job-scope', 'v12', '--acceptance', 'Independently reviewed', '--template', 'implementation-review/1']
        with mock.patch.object(templates, 'MAX_STATEMENT', 64):
            _, err = self.stack(*argv, expected=1)
            # A143 join: `revise` is a command-table entry rendered by 082's one renderer, so its `<text>` blank is labelled.
            self.assertIn("Job " + receipt['display_id'] + "'s objective is 80 characters and a scheduled Job's is at most 64; "
                          "shorten it with Template, not runnable as shown; first replace <text>: `baton-v12-stack job revise "
                          + receipt['display_id'] + " --objective '<text>' --request-id ", err)
            self.assertIn(" --instance " + self.selector + "`, then schedule it", err)
            self.assertFalse(os.path.exists(self.request_file))
            self.stack('job', 'revise', receipt['display_id'], '--instance', self.selector, '--objective', 'x' * 64,
                       '--request-id', request_id())
            out, _ = self.stack(*argv)
        self.assertEqual(json.loads(out)['job_id'], self.job)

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
                                           '--job-scope', 'v12', '--acceptance', 'Reviewed',
                                           '--template', 'implementation-review/1'])
        self.assertNotEqual(code, 0)
        self.assertIn('pool add-worker', err.getvalue() + out.getvalue())
        self.assertIn('before scheduling a Run that owes that stage', ' '.join((err.getvalue() + out.getvalue()).split()))


class EveryNamedCommandParses(unittest.TestCase):
    """Review 2026-12-15 (round 3): every command a refusal or hint of this Job
    names parses with its operands. The docs test does not read Python strings."""

    SAMPLE = dict(job='0AB', run='20000000-0000-4000-8000-000000000009', instance='INSTANCE', tier='3', fit='compiler')

    def parses(self, command):
        from tests.tools import test_terminal_job_archive
        test_terminal_job_archive.RefusalCommandsParse('test_every_named_command_parses_through_the_release_router').parses(command)

    def test_every_installed_step_parses_under_the_installed_router(self):
        named = [(objective_revision, key) for key in objective_revision.STEPS] + [(objective_revision, 'close'), (objective_revision, 'status'),
                                                                                  (objective_revision, 'create')]
        named += [(job_capture_command, key) for key in job_capture_command.STEPS] + [(job_capture_command, 'status')]
        for module, key in named:
            command = module.step(key, **self.SAMPLE).split('`')[1]
            with self.subTest(step=key, command=command):
                self.parses(command)
        # 080: the one `job schedule J` argv every hint renders (`templates.schedule_words`), with and without a Run id.
        import shlex
        from baton_v12.job_manager import templates
        for words in (templates.schedule_words('0AB', 'INSTANCE'), templates.schedule_words('0AB', run_id='<new-uuid>')):
            with self.subTest(step='schedule', command=words):
                self.parses(shlex.join(['baton-v12-stack', *words]))

    def test_082_a_named_retry_carries_the_owners_own_tier_and_kind(self):
        """082 review r1: `--from FILE --tier 3 --fit compiler` names the revise with tier 3 and kind compiler, never a
        fixed tier 2; only what the owner did not give is a labelled blank."""
        from tools import command_errors
        with self.assertRaises(command_errors.CommandRefusal) as refused:
            job_capture_command.create_main(['--instance', '/i.json', '--from', '/jobs.md', '--tier', '3', '--fit', 'compiler'])
        said = str(refused.exception)
        self.assertIn("--instance /i.json --tier 3 --fit compiler --request-id ", said)
        self.assertIn("Template, not runnable as shown; first replace <job>: ", said)
        with self.assertRaises(command_errors.CommandRefusal) as refused:
            job_capture_command.create_main(['--instance', '/i.json', '--from', '/jobs.md', '--tier', '1'])
        self.assertIn("--tier 1 --fit '<kind>'", str(refused.exception))

    def test_082_a_stale_nomination_names_one_instance_in_every_command(self):
        """082 review r2: status and schedule in one refusal complete the same instance (`command_line.instance`)."""
        from baton_v12 import command_line
        token = command_line.SELECTED.set('/srv/i.json')
        try:
            said = objective_revision.stale_nomination(dict(display_id='0AB', objective_revision=1), dict(objective_revision=2))
        finally:
            command_line.SELECTED.reset(token)
        self.assertNotIn('<instance', said)
        self.assertEqual(said.count('--instance /srv/i.json'), 2, said)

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
