"""Job 06C: `job export` / `job load`, the release upgrade path (DESIGN DEP-3a).

Two really installed instances: the source, holding open, parked, revised,
tagged, discussed, prerequisite-linked and closed Jobs, and a FRESH instance
with its own Authority identity that loads the export. Deterministic, no
Docker, no provider.
"""
import contextlib
import io
import json
import os
import re
from pathlib import Path
from uuid import uuid4

from baton_v12.authority import Authority
from tools import instance, job_export, project_catalog, stack_command
from tests.tools import test_connected_creation, test_job_capture_command

SCHEMA_FILE = Path(__file__).resolve().parents[3] / 'docs' / 'job-export.schema.json'
STAMPS = ('app_version', 'source_authority_uuid', 'exported_at')


class ExportAndLoad(test_connected_creation.ConnectedCreationCase):

    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.source_state = self.state
        self.selector = instance.layout(self.state)['instance']
        self.owner = project_catalog._authenticate(instance.read(self.selector), self.selector)
        self.populate()

    # -- fixtures --------------------------------------------------------------

    def stack(self, *argv, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = stack_command.cli(list(argv))
        self.assertEqual(code, expected, (out.getvalue(), err.getvalue()))
        return out.getvalue(), err.getvalue()

    def create(self, title, objective, *argv):
        out, _ = self.stack('job', 'create', '--instance', self.selector, '--project', self.creation_project, '--title', title,
                            '--objective', objective, '--request-id', test_job_capture_command.request_id(), '--json', *argv)
        return json.loads(out)['work_id']

    def populate(self):
        """Open (revised, tiered, tagged, discussed across two threads), a prerequisite edge, and closed Jobs:
        accepted with an acceptance line, cancelled, and satisfied elsewhere by a main commit and by a Run."""
        from baton_v12.authority import satisfied_elsewhere
        from tools import disposition_command
        self.first = self.create('First idea · café', 'Try the first idea', '--label', 'idea', '--tier', '2', '--fit', 'docs')
        self.stack('job', 'revise', self.first, '--instance', self.selector, '--objective', 'Sharper first idea',
                   '--request-id', test_job_capture_command.request_id())
        self.second = self.create('Second idea', 'Needs the first', '--label', 'idea', '--label', 'later')
        self.done = self.create('Done already', 'Accepted')
        self.dropped = self.create('Dropped', 'Not wanted')
        self.on_main = self.create('On main', 'Delivered by a commit')
        self.by_run = self.create('By a Run', 'Completed by the owner')
        acceptance = {name: 'source-' + name for name in disposition_command.ACCEPTANCE_MEMBERS}
        acceptance['schema'] = disposition_command.ACCEPTANCE_SCHEMA
        self.run_id = str(uuid4())
        with Authority.open(self.owned['authority_store']) as authority:
            authority.tag_work(self.owner, work=self.first, key='area', value='tui', operation_id=str(uuid4()))
            for thread in ('design', 'ops'):
                authority.open_work_thread(self.owner, work=self.first, thread=thread, operation_id=str(uuid4()))
            # One publication order across threads: A1, B2, A3 (review C-b).
            for thread, body in (('design', 'A1 question'), ('ops', 'B2 note'), ('design', 'A3 answer: multi\nline')):
                authority.post_work_discussion(self.owner, work=self.first, thread=thread, body=body, operation_id=str(uuid4()))
            authority.add_prerequisite(self.owner, work_id=self.second, requires=self.first, operation_id=str(uuid4()))
            authority.grant_capability(self.owner.participant, 'close')
            for work, outcome, rationale in (
                    (self.done, 'satisfying', disposition_command._composed_rationale('owner: accepted', acceptance)),
                    (self.dropped, 'cancelled', 'owner: cancelled'),
                    (self.on_main, 'satisfied-elsewhere', satisfied_elsewhere.compose('on main', 'main-commit', 'a' * 40, self.on_main)),
                    (self.by_run, 'satisfied-elsewhere', satisfied_elsewhere.compose('owner: done', 'job', self.run_id, self.by_run))):
                authority._core.close(work, operation_id=str(uuid4()), outcome=outcome, rationale=rationale,
                                      actor=self.owner.participant)

    def export(self, selector, name):
        path = os.path.join(self.root, name)
        out, _ = self.stack('job', 'export', '--instance', selector, '--output', path)
        self.assertIn('exported ', out)
        return path, json.loads(Path(path).read_text())

    def fresh_instance(self):
        """A second, empty instance of the same release. The installer fixture's worker documents are sealed over
        one Authority identity, so it shares the source's; `test_ids_from_another_authority_are_kept` covers a
        file whose canonical IDs another Authority minted."""
        self.state = os.path.join(self.root, 'fresh-deployment', 'instance')
        self.persisted_identity(self.config['authority_uuid'])
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        selector = instance.layout(self.state)['instance']
        self.assertNotEqual(selector, self.selector)
        self.assertEqual(self.works(selector), {})
        return selector

    def load(self, selector, path, request=None, *argv, expected=0):
        return self.stack('job', 'load', '--instance', selector, '--input', path, '--project', self.creation_project,
                          '--request-id', request or str(uuid4()), *argv, expected=expected)

    def works(self, selector):
        with Authority.open_readonly(instance.layout(instance.read(selector)['destination'])['authority_store']) as authority:
            return {work: authority.project_work(work) for work in authority.works_with_labels()}

    # -- tests -------------------------------------------------------------------

    def test_round_trip_into_a_fresh_instance_is_lossless(self):
        path, exported = self.export(self.selector, 'first.json')
        self.assertEqual((exported['schema'], exported['export_version']), (job_export.SCHEMA, job_export.EXPORT_VERSION))
        self.assertEqual(exported['app_version'], Path(SCHEMA_FILE.parents[1], 'python', 'VERSION').read_text().strip())
        by_id = {job['job_id']: job for job in exported['jobs']}
        first = by_id[self.first]
        self.assertEqual((first['title'], first['objective'], first['tier'], first['fit'], first['labels'], first['tags']),
                         ('First idea · café', 'Sharper first idea', 2, 'docs', ['idea'], [dict(key='area', value='tui')]))
        self.assertEqual([t['name'] for t in first['threads']], ['design', 'ops'])
        self.assertEqual([(m['thread'], m['body']) for m in first['messages']],
                         [('design', 'A1 question'), ('ops', 'B2 note'), ('design', 'A3 answer: multi\nline')])
        self.assertEqual(by_id[self.second]['prerequisites'], [self.first])
        self.assertEqual(by_id[self.first]['state'], 'open')
        # Review C-c: the owner's prose only; a citation that means the same everywhere stays typed; a Run's does not.
        closures = {w: (by_id[w]['outcome'], by_id[w]['rationale'], by_id[w]['evidence'])
                    for w in (self.done, self.dropped, self.on_main, self.by_run)}
        self.assertEqual(closures, {self.done: ('satisfying', 'owner: accepted', None),
                                    self.dropped: ('cancelled', 'owner: cancelled', None),
                                    self.on_main: ('satisfied-elsewhere', 'on main', dict(kind='main-commit', reference='a' * 40)),
                                    self.by_run: ('satisfying', 'owner: done', None)})
        text = Path(path).read_text()
        for leaked in (self.run_id, 'source-proposal_id', 'owner-closure-acceptance', 'owner-satisfied-elsewhere'):
            self.assertNotIn(leaked, text)
        fresh = self.fresh_instance()
        out, _ = self.load(fresh, path)
        self.assertIn(str(len(exported['jobs'])) + ' loaded, 0 unchanged', out)
        loaded = self.works(fresh)
        self.assertEqual(set(loaded), set(by_id), 'canonical IDs are kept')
        self.assertEqual({w: (row['display_id'], row['status'], row['phase']) for w, row in loaded.items()},
                         {w: (job['display_id'], job['state'], 'parked' if job['state'] == 'open' else None)
                          for w, job in by_id.items()}, 'display IDs kept; open loads parked, closed loads closed')
        _, again = self.export(fresh, 'second.json')
        self.assertEqual({k: v for k, v in again.items() if k not in STAMPS},
                         {k: v for k, v in exported.items() if k not in STAMPS}, 'every carried field round-trips')

    def test_ids_from_another_authority_are_kept(self):
        path, exported = self.export(self.selector, 'jobs.json')
        text = Path(path).read_text()
        prefix = exported['jobs'][0]['job_id'].split('-')[0]
        self.assertNotEqual(prefix, '0123abcd')
        Path(path).write_text(text.replace(prefix + '-W', '0123abcd-W'))
        fresh = self.fresh_instance()
        self.load(fresh, path)
        self.assertEqual(set(self.works(fresh)), {job['job_id'].replace(prefix, '0123abcd') for job in exported['jobs']})
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(again['jobs'], json.loads(Path(path).read_text())['jobs'])

    def test_loading_twice_creates_no_duplicates_and_the_same_request_replays(self):
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        request = str(uuid4())
        first, _ = self.load(fresh, path, request)
        before = self.works(fresh)
        replayed, _ = self.load(fresh, path, request)
        self.assertEqual(replayed, first, 'the same request id replays its first result')
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)
        self.assertEqual(self.works(fresh), before)
        # The same id with another file refuses, naming the argument.
        other = os.path.join(self.root, 'other.json')
        changed = dict(exported, jobs=[job for job in exported['jobs'] if not job['prerequisites']][:1])
        Path(other).write_text(json.dumps(changed))
        _, err = self.load(fresh, other, request, expected=2)
        self.assertRegex(err, 'already bound to `job load` with other arguments: --input')
        # Loading the source's own export back into it changes nothing.
        out, _ = self.load(self.selector, path)
        self.assertIn('0 loaded', out)

    def test_an_id_clash_refuses_the_whole_load_with_the_fix(self):
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        clash = json.loads(Path(path).read_text())
        target = next(job for job in clash['jobs'] if job['job_id'] == self.first)
        target['title'] = 'Another Job with the same ID'
        Path(path).write_text(json.dumps(clash))
        self.load(fresh, path)
        Path(path).write_text(json.dumps(exported))
        before = self.works(fresh)
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'already holds Job .*' + self.first + r'.* with other title .*'
                         'Load into a fresh instance .*remove that Job from .*nothing was loaded')
        self.assertEqual(self.works(fresh), before)
        # A display ID held by another Job refuses too.
        moved = json.loads(Path(path).read_text())
        taken = next(job for job in moved['jobs'] if job['job_id'] == self.second)['display_id']
        one = next(job for job in moved['jobs'] if job['job_id'] == self.first)
        one.update(job_id=one['job_id'].split('-')[0] + '-W7', display_id=taken)
        Path(path).write_text(json.dumps(dict(moved, jobs=[one])))
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'Job ID ' + taken + ' of .* is held by another Job')
        self.assertEqual(self.works(fresh), before)

    def test_another_export_version_refuses_naming_both_versions_and_the_importer(self):
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        for version in (0, 2, None, '1', True, 1.0):
            with self.subTest(version=version):
                Path(path).write_text(json.dumps(dict(exported, export_version=version)))
                _, err = self.load(fresh, path, expected=2)
                self.assertRegex(err, 'is export version ' + json.dumps(version).replace('"', '.')
                                 + r' .*loads export version 1 only\. An importer must convert')
        self.assertEqual(self.works(fresh), {})

    def test_the_file_carries_no_credentials_runs_or_configuration(self):
        path, exported = self.export(self.selector, 'jobs.json')
        self.assertEqual(oct(os.stat(path).st_mode & 0o777), oct(0o600))
        self.assertEqual(set(exported), set(job_export.FILE_MEMBERS))
        for job in exported['jobs']:
            self.assertEqual(set(job), set(job_export.JOB_MEMBERS))
        text = Path(path).read_text().lower()
        for word in ('credential', 'token', 'broker', 'secret', 'run_id', 'pool', 'evidence_ref', 'receipt', 'oauth'):
            self.assertNotIn(word, text)
        selected = instance.read(self.selector)
        for place in ('authority_store', 'job_store', 'destination'):
            self.assertNotIn(str(selected.get(place) or instance.layout(selected['destination']).get(place)), Path(path).read_text())
        # An existing output is refused; nothing is overwritten.
        _, err = self.stack('job', 'export', '--instance', self.selector, '--output', path, expected=2)
        self.assertIn('already exists', err)

    def test_the_schema_file_names_exactly_the_members_written(self):
        schema = json.loads(SCHEMA_FILE.read_text())
        self.assertEqual(schema['properties']['export_version']['const'], job_export.EXPORT_VERSION)
        self.assertEqual(schema['properties']['schema']['const'], job_export.SCHEMA)
        self.assertEqual(tuple(schema['required']), job_export.FILE_MEMBERS)
        self.assertEqual(tuple(schema['$defs']['job']['required']), job_export.JOB_MEMBERS)
        from baton_v12.authority.core import INTAKE_OUTCOMES
        self.assertEqual(set(schema['$defs']['job']['properties']['outcome']['enum']) - {None}, set(INTAKE_OUTCOMES))

    # -- review r1 --------------------------------------------------------------

    def test_a_null_display_id_is_assigned_once_and_matches_on_a_later_load(self):
        """Review C-e (and P: the binding and the act sign one digest of a Unicode file)."""
        from baton_v12.authority.job_load import jobs_sha256
        path, exported = self.export(self.selector, 'jobs.json')
        for job in exported['jobs']:
            job['display_id'] = None
        Path(path).write_text(json.dumps(exported, ensure_ascii=False))
        fresh = self.fresh_instance()
        out, _ = self.load(fresh, path, None, '--json')
        self.assertEqual(json.loads(out)['jobs_sha256'], jobs_sha256(job_export.read_export(path)))
        self.assertTrue(all(row['display_id'] for row in self.works(fresh).values()))
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)

    def test_a_later_load_never_adds_a_tier_and_the_interrupted_load_completes_its_own(self):
        """Review C-f and concern 1; review r2 C-f: replay advice only for a genuinely interrupted load."""
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import cost_tier
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        first = str(uuid4())
        refused = ContractRefusal('refused', 'precondition', 'the Job store is busy')
        with mock.patch.object(cost_tier, 'record_asked', side_effect=refused):
            _, err = self.load(fresh, path, first, expected=2)
        self.assertIn(str(len(exported['jobs'])) + ' Jobs were loaded, but recording their tiers and kinds failed', err)
        self.assertIn('rerun this same command to complete them: baton-v12-stack job load --instance ' + fresh, err)
        self.assertNotIn('nothing was loaded', err)
        # Another request never completes it, and names the load that must.
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'was recorded by the load ' + first + ', which did not finish recording its tier and fit; complete it '
                         'by rerunning that load: baton-v12-stack job load .*--request-id ' + first)
        # Another file is not that load's: its tier differs from what the interrupted load asked, so the ordinary fix.
        changed = json.loads(Path(path).read_text())
        tiered = next(job for job in changed['jobs'] if job['tier'] is not None)
        tiered['tier'] += 1
        other = os.path.join(self.root, 'changed.json')
        Path(other).write_text(json.dumps(changed))
        def ordinary_clash():
            _, err = self.load(fresh, other, expected=2)
            self.assertRegex(err, 'already holds Job .*' + tiered['job_id'] + '.* with other tier')
            self.assertNotIn('was recorded by the load', err)
        ordinary_clash()
        self.load(fresh, path, first)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(again['jobs'], exported['jobs'])
        # The load finished: a changed file after it is an ordinary clash too (the reviewer's reproduction).
        ordinary_clash()
        # A Job made here without a tier is never given one by a load.
        native = json.loads(Path(path).read_text())
        target = next(job for job in native['jobs'] if job['job_id'] == self.second)
        target['tier'] = 3
        Path(path).write_text(json.dumps(native))
        _, err = self.load(self.selector, path, expected=2)
        self.assertRegex(err, 'already holds Job .*' + self.second + '.* with other tier')

    def test_an_installed_release_prints_commands_its_own_executable_runs(self):
        """Review r2 K: an export retry names the running (unpacked release's) executable. Review r3 K: the next step,
        `job load`, runs on the FRESH instance, so it names THAT instance's installed command (`instance.verify` refuses
        any other); the printed line, its placeholders filled, is executed."""
        import shlex
        from unittest import mock
        from baton_v12 import command_line
        release = os.path.join(self.root, 'unpacked-release', 'distro', 'baton-v12-stack')
        output = os.path.join(self.root, 'k.json')
        # The running release's executable, at its one owner (`command_line.executable`, what frozen answers).
        with mock.patch.object(command_line, 'executable', lambda bundled=None: release):
            out, _ = self.stack('job', 'export', '--instance', self.selector, '--output', output)
            _, err = self.stack('job', 'export', '--instance', self.selector, '--output', output, expected=2)
        self.assertIn(release + ' job export --instance', err)
        printed = out.split('and run: ', 1)[1].split(' (NEW_UUID from uuidgen)', 1)[0]
        fresh = self.fresh_instance()
        held = instance.read(fresh)
        argv = [word.replace(job_export.NEW_INSTANCE_DIR, held['destination'], 1)
                if word.startswith(job_export.NEW_INSTANCE_DIR) else word for word in shlex.split(printed)]
        argv = [str(uuid4()) if word == 'NEW_UUID' else word for word in argv]
        self.assertEqual(argv[0], held['command'])
        self.assertNotEqual(os.path.dirname(argv[0]), os.path.dirname(release))
        self.assertEqual(argv[1:3], ['job', 'load'])
        self.assertEqual(argv[argv.index('--instance') + 1], fresh)
        # Frozen, only the instance's own command passes `instance.verify`; the export's would be refused.
        with mock.patch.object(stack_command, 'frozen', return_value=True):
            for running, refused in ((argv[0], False), (release, True)):
                with mock.patch.object(stack_command, 'executable', return_value=running):
                    if refused:
                        with self.assertRaisesRegex(instance.InstanceRefusal, 'drives its OWN instance'):
                            instance.verify(held)
                    else:
                        instance.verify(held)
        loaded, _ = self.stack(*argv[1:])
        self.assertIn(' loaded, 0 unchanged', loaded)
        self.assertEqual(set(self.works(fresh)), {job['job_id'] for job in json.loads(Path(output).read_text())['jobs']})

    def test_a_tier_job_create_accepts_is_accepted_by_load(self):
        """Review r3 D: load checks a tier as `job create` does (the one owner scale, overlay included)."""
        from baton_v12.job_manager import model_catalog
        path, exported = self.export(self.selector, 'jobs.json')
        target = next(job for job in exported['jobs'] if job['job_id'] == self.first)
        target['tier'] = 5
        Path(path).write_text(json.dumps(exported))
        fresh = self.fresh_instance()
        _, err = self.load(fresh, path, expected=2)
        self.assertIn('Job ' + self.first + ': ', err)
        self.assertEqual(self.works(fresh), {})
        overlay = Path(model_catalog.overlay_path(self.state))
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text(json.dumps({'schema': model_catalog.SCHEMA, 'models': [
            {'pattern': 'claude-opus-5-5@max', 'vendor': 'anthropic', 'family': 'opus', 'tier': 5, 'fitted_for': []}]}))
        self.load(fresh, path)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(next(job for job in again['jobs'] if job['job_id'] == self.first)['tier'], 5)
        out, _ = self.stack('job', 'create', '--instance', fresh, '--project', self.creation_project, '--title', 'Five',
                            '--objective', 'Start at five', '--tier', '5', '--request-id', str(uuid4()), '--json')
        self.assertEqual(json.loads(out)['tier'], 5)

    def test_a_scheduled_job_interrupted_before_its_receipt_exports_its_retained_task(self):
        """Review C-a: the committed creation receipt first, then the Run's retained request."""
        from unittest import mock
        from baton_v12.job_manager import creation, creation_requests, work_views
        authority = mock.Mock(work_project=lambda work: dict(job_id='run-1'))
        retained = dict(request=dict(task=dict(task_id='Scheduled name', statement='Scheduled objective')))
        with mock.patch.object(creation, 'created_receipt', return_value=None), \
                mock.patch.object(creation_requests, 'retained_request', return_value=retained):
            self.assertEqual(work_views.scheduled_text(authority, object(), 'W'), ('Scheduled name', 'Scheduled objective'))
        with mock.patch.object(creation, 'created_receipt', return_value=dict(display_name='Created', task=dict(statement='Text'))):
            self.assertEqual(work_views.scheduled_text(authority, object(), 'W'), ('Created', 'Text'))

    def test_an_inaccessible_job_store_refuses_the_export_instead_of_dropping_tiers(self):
        """Review concern 2: a dangling Job store link is not an absent store."""
        place = instance.read(self.selector)['job_store']
        os.rename(place, place + '.moved')
        os.symlink(place + '.gone', place)
        output = os.path.join(self.root, 'never.json')
        _, err = self.stack('job', 'export', '--instance', self.selector, '--output', output, expected=2)
        self.assertIn('is inaccessible (it is a link to nothing)', err)
        self.assertFalse(os.path.exists(output))

    # -- owner ruling 2026-12-20 (option A): the new release's export reads an older release's instance ----------

    def earlier_release(self):
        """This instance, as an EARLIER release installed it: its recorded runtime is another one (so every command
        that verifies the runtime refuses it), and its stores are the formats the earliest supported releases write
        (Authority schema 12, Job store schema 19; this fixture fails, and needs a frozen store, once they change)."""
        import sqlite3
        selected = instance.read(self.selector)
        for store, version in ((self.owned['authority_store'], 12), (selected['job_store'], 19)):
            with contextlib.closing(sqlite3.connect('file:' + store + '?mode=ro', uri=True)) as db:
                self.assertEqual(db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0], str(version))
        document = json.loads(Path(self.selector).read_text())
        document['runtime'] = dict(document['runtime'], digest='0' * 64)
        Path(self.selector).write_text(json.dumps(document))
        with self.assertRaisesRegex(instance.InstanceRefusal, 'is not the one this instance was prepared with'):
            instance.verify(instance.read(self.selector))

    def snapshot(self):
        root = instance.read(self.selector)['destination']
        return {str(p): p.read_bytes() for p in Path(root).rglob('*')
                if p.is_file() and not p.name.endswith(('-wal', '-shm'))}

    def test_the_new_export_reads_an_earlier_releases_instance_and_writes_nothing_there(self):
        self.earlier_release()
        before = self.snapshot()
        path, exported = self.export(self.selector, 'old.json')
        self.assertEqual(self.snapshot(), before, 'nothing in the old instance was written')
        self.assertEqual({job['job_id'] for job in exported['jobs']} >= {self.first, self.second, self.done}, True)
        fresh = self.fresh_instance()
        self.load(fresh, path)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(again['jobs'], exported['jobs'])

    def test_a_store_the_export_cannot_read_is_refused_naming_why(self):
        import sqlite3
        self.earlier_release()
        store = self.owned['authority_store']
        with contextlib.closing(sqlite3.connect(store)) as db, db:
            db.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
        output = os.path.join(self.root, 'never.json')
        _, err = self.stack('job', 'export', '--instance', self.selector, '--output', output, expected=2)
        self.assertRegex(err, 'this `job export` cannot read the instance at .*instance.json: .*99.* It reads an instance whose stores are '
                         + re.escape('in the formats this release reads (' + job_export.source_formats() + ')') + '.*Nothing was written')
        self.assertFalse(os.path.exists(output))

    def test_the_load_moves_the_team_name_in_one_step_and_not_while_the_old_instance_serves(self):
        """08D (finding D51): the team name `<folder>/<team>` names the team's live instance. A later release's fresh
        instance records the same team name; its `job load` refuses, loading nothing and naming the old instance's
        stop command, while the old instance serves, and otherwise moves the name to itself after the load. The old
        instance is then retired and says so; every command takes `--instance` through the name, by its real path."""
        from unittest import mock
        from tools import instance_name, stack
        path, exported = self.export(self.selector, 'jobs.json')
        folder, old = instance_name.beside(instance.read(self.selector)['destination'])
        name = os.path.join(folder, 'acme')
        instance.publish(self.selector, dict(instance.read(self.selector), team='acme'))
        self.assertIsNone(instance_name.name_instance(instance.read(self.selector)['destination'], 'acme'))   # the first install
        self.assertEqual(os.readlink(name), old)
        self.assertIsNone(instance.team_notice(instance.read(self.selector)))
        fresh = self.fresh_instance()
        # What `bootstrap --team acme` records on a later release: the team name and its instance before this one.
        self.assertEqual(instance_name.predecessor(instance.read(fresh)['destination'], 'acme'), old)
        instance.publish(fresh, dict(instance.read(fresh), team='acme', team_predecessor=old))
        # Review r1 #3: before its load the fresh instance AWAITS the name; it is not retired.
        self.assertEqual(instance.team_notice(instance.read(fresh)), 'awaiting load: the team name acme still names '
                         + os.path.join(folder, old) + '; `job load` on this instance moves it here once that instance is stopped')
        with mock.patch.object(stack, 'serving', lambda root: [('manager', stack.LIVE)]):
            _, err = self.load(fresh, path, None, expected=2)
        self.assertIn('the team name ' + name + ' names ' + os.path.join(folder, old) + ', whose manager is live', err)
        self.assertIn('nothing was loaded', err)
        self.assertIn('stop: stop the team\'s earlier instance', err)
        self.assertIn(' stop', err.split('stop: stop the team\'s earlier instance', 1)[1])
        self.assertEqual(self.works(fresh), {}, 'nothing was loaded')
        self.assertEqual(os.readlink(name), old, 'the name was not moved')
        request = str(uuid4())
        out, _ = self.load(fresh, path, request)
        _, new = instance_name.beside(instance.read(fresh)['destination'])
        self.assertEqual(os.readlink(name), new, 'the name moved to the fresh instance')
        self.assertIn('team name ' + name + ' now names this instance (' + new + '); ' + os.path.join(folder, old)
                      + ' is retired and kept as it was', out)
        self.assertEqual(set(self.works(fresh)), {job['job_id'] for job in exported['jobs']})
        self.assertEqual([one for one in os.listdir(folder) if '.moving-' in one], [], 'no link was left behind')
        # The old instance is retired and says so, naming the live one's own status command; the live one is not.
        said = instance.team_notice(instance.read(self.selector))
        self.assertTrue(said.startswith('retired: the team name acme names the live instance ' + name + ' ('
                                        + os.path.join(folder, new) + '); this instance is kept as it was'), said)
        self.assertIn(' status', said)
        self.assertIsNone(instance.team_notice(instance.read(fresh)))
        for selector, first in ((self.selector, said), (fresh, 'Jobs (')):
            shown = io.StringIO()
            self.assertEqual(stack.main(['--instance', selector, 'status'], stream=shown), 0)
            self.assertTrue(shown.getvalue().startswith(first), shown.getvalue())
        # The same load again moves nothing and says nothing of the name.
        again, _ = self.load(fresh, path, request)
        self.assertNotIn('team name', again)
        # Every command takes --instance through the name and records the real path.
        through = os.path.join(name, 'instance', instance.FILENAME)
        self.assertEqual(stack_command.selected(['status', '--instance', through]),
                         ['status', '--instance=' + os.path.realpath(fresh)])
        # Review r1 #1: A -> B -> C. A replay of B's completed load, with C stopped, leaves the name on C: B is retired.
        os.makedirs(os.path.join(folder, 'third', 'instance'))
        Path(folder, 'third', 'instance', instance.FILENAME).write_text('{}')
        self.assertEqual(instance_name.name_instance(os.path.join(folder, 'third', 'instance'), 'acme'), new)
        replay, _ = self.load(fresh, path, request)
        self.assertEqual(os.readlink(name), 'third', 'a retired instance\'s replayed load moves nothing')
        self.assertIn('retired: the team name acme names the live instance ' + name + ' (' + os.path.join(folder, 'third')
                      + '); this instance is kept as it was; the team name was not moved', replay)
        # Review r2 #1: interrupted BEFORE the rename. An instance still pending on its predecessor (`old`) while a
        # later one (`third`) took the name never takes it back: its load leaves the name and says so.
        os.makedirs(os.path.join(folder, 'pending', 'instance'))
        pending = dict(instance.read(fresh), destination=os.path.join(folder, 'pending', 'instance'), team_predecessor=old)
        said = io.StringIO()
        self.assertIsNone(job_export._team_name_free(pending, said))
        self.assertEqual(said.getvalue(), 'retired: the team name acme names the live instance ' + name + ' ('
                         + os.path.join(folder, 'third') + '); this instance is kept as it was; the team name was not moved\n')
        self.assertEqual(os.readlink(name), 'third')
        # Review r1 D: a dangling name names no live instance, through the one validated resolver.
        os.rename(os.path.join(folder, 'third'), os.path.join(folder, 'gone'))
        self.assertEqual(instance_name.team_target(instance.read(fresh)['destination'], 'acme'), (name, None))
        self.assertIsNone(instance.team_notice(instance.read(fresh)))
