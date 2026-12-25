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
import shlex
from pathlib import Path
from unittest import mock
from uuid import uuid4

from baton_v12.authority import Authority
from tools import command_errors, instance, job_export, project_catalog, stack_command
from tests.job_manager import fixtures as job_manager_fixtures
from tests.tools import test_connected_creation, test_job_capture_command, test_parked_work_nomination

SCHEMA_FILE = Path(__file__).resolve().parents[3] / 'docs' / 'job-export.schema.json'
STAMPS = ('app_version', 'source_authority_uuid', 'exported_at')


# Job 09C: THE TWO TABLES JOB STORE SCHEMA 20 CHANGED (084L), FROZEN AS SCHEMA 19 WROTE THEM -- the format the
# previous release installs and this release's `job export` reads (`JobStore.EXPORT_READABLE`, DESIGN DEP-3a).
SCHEMA_19_TABLES = ("""CREATE TABLE pool_workers (
  generation INTEGER NOT NULL REFERENCES pool_generations(generation),
  worker_id TEXT NOT NULL,
  lane TEXT NOT NULL CHECK (lane IN ('implementation', 'publication', 'review')),
  participant TEXT NOT NULL,
  canonical_principal TEXT NOT NULL,
  profile_name TEXT NOT NULL,
  profile_digest TEXT NOT NULL,
  eligible_kinds TEXT NOT NULL,
  PRIMARY KEY (generation, worker_id),
  UNIQUE (generation, participant),
  UNIQUE (generation, worker_id, lane, participant, canonical_principal)
)""", """CREATE TABLE stage_allocations (
  assignment_id TEXT PRIMARY KEY,
  stage_id TEXT NOT NULL,
  episode INTEGER NOT NULL,
  generation INTEGER NOT NULL,
  worker_id TEXT NOT NULL,
  lane TEXT NOT NULL CHECK (lane IN ('implementation', 'publication', 'review')),
  participant TEXT NOT NULL,
  canonical_principal TEXT NOT NULL,
  preferred_worker_id TEXT,
  selection_outcome TEXT NOT NULL CHECK (selection_outcome IN
    ('initial', 'preferred', 'fallback')),
  allocation_state TEXT NOT NULL CHECK (allocation_state IN
    ('reserved', 'recovery-required', 'released')),
  reserved_at TEXT NOT NULL,
  recovery_required_at TEXT,
  released_at TEXT,
  release_reason TEXT,
  FOREIGN KEY (stage_id, episode) REFERENCES episodes(stage_id, episode),
  FOREIGN KEY (generation, worker_id, lane, participant, canonical_principal)
    REFERENCES pool_workers(generation, worker_id, lane, participant,
                            canonical_principal),
  CHECK ((allocation_state = 'reserved' AND recovery_required_at IS NULL
          AND released_at IS NULL AND release_reason IS NULL)
      OR (allocation_state = 'recovery-required'
          AND recovery_required_at IS NOT NULL AND released_at IS NULL
          AND release_reason IS NULL)
      OR (allocation_state = 'released' AND released_at IS NOT NULL
          AND release_reason IS NOT NULL))
)""")


def as_schema_19(path):
    """A schema-20 Job store holding no pool worker or allocation, rewritten as schema 19 wrote it: the two changed
    tables (and their indexes) in their schema-19 form, and the recorded version 19."""
    import sqlite3
    tables = ('stage_allocations', 'pool_workers')
    with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
        assert db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == '20'
        for table in tables:
            assert db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0, table
        indexes = [sql for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL AND tbl_name IN (?, ?)", tables)]
        db.execute('PRAGMA foreign_keys = OFF')
        db.execute('BEGIN IMMEDIATE')
        for table in tables:
            db.execute('DROP TABLE ' + table)
        for ddl in (*SCHEMA_19_TABLES, *indexes):
            db.execute(ddl)
        db.execute("UPDATE meta SET value = '19' WHERE key = 'schema_version'")
        db.execute('COMMIT')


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

    def create(self, title, objective, *argv, selector=None):
        out, _ = self.stack('job', 'create', '--instance', selector or self.selector, '--project', self.creation_project, '--title', title,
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
            for work, outcome, rationale in (
                    (self.done, 'satisfying', disposition_command._composed_rationale('owner: accepted', acceptance)),
                    (self.dropped, 'cancelled', 'owner: cancelled'),
                    (self.on_main, 'satisfied-elsewhere', satisfied_elsewhere.compose('on main', 'main-commit', 'a' * 40, self.on_main)),
                    (self.by_run, 'satisfied-elsewhere', satisfied_elsewhere.compose('owner: done', 'job', self.run_id, self.by_run))):
                authority._core.close(work, operation_id=str(uuid4()), outcome=outcome, rationale=rationale,
                                      actor=self.owner.participant)

    # 084S: the template these fixtures' Run-less Jobs are given before a load (load refuses a null one).
    NAMED = 'implementation-review/4'

    def export(self, selector, name, *, fill=True):
        """The export file and its document; FILL: each null template (a Job that never had a Run) set to `NAMED` in
        both, as the operator does before a load. `self.unnamed`: the Jobs it filled."""
        path = os.path.join(self.root, name)
        out, _ = self.stack('job', 'export', '--instance', selector, '--output', path)
        self.assertIn('exported ', out)
        return path, (self.named(path) if fill else json.loads(Path(path).read_text()))

    def named(self, path):
        """The export file at PATH with each null template set to `NAMED`; `self.unnamed`: the Jobs it named."""
        document = json.loads(Path(path).read_text())
        self.unnamed = [job['job_id'] for job in document['jobs'] if job['template'] is None]
        if self.unnamed:
            for job in document['jobs']:
                job['template'] = job['template'] or self.NAMED
            Path(path).write_text(json.dumps(document, ensure_ascii=False))
        return document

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
        # 084S: a Job that never had a Run carries a null template (the member is always written); the operator names
        # one before the load (`export`'s fill).
        self.assertEqual(set(self.unnamed), set(by_id))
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

    def test_the_owner_closes_a_parked_loaded_job_on_a_fresh_instance(self):
        """08X (pilot D56): a fresh install's owner holds close in the deployment scope, where `job load` (like
        `job create`) makes its Jobs, so it closes a parked loaded Job; a participant that is not the owner refuses,
        naming the owner's grant repair."""
        path, _ = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        self.load(fresh, path)
        loaded = self.works(fresh)
        self.assertEqual((loaded[self.first]['phase'], loaded[self.second]['phase']), ('parked', 'parked'))
        self.assertEqual({row['scope'] for row in loaded.values()}, {'scope:deployment'})
        owner = project_catalog._authenticate(instance.read(fresh), fresh).participant
        close = ('job', 'close', self.second, '--instance', fresh, '--outcome', 'non-satisfying', '--rationale', 'owner: not now')
        request = str(uuid4())
        _, err = self.stack(*close, '--participant', 'baton.approver-review', '--request-id', request, expected=2)
        self.assertIn('does not hold the close capability', err)
        # The owner holds close, so the one exit is this close as the owner (argv data), and no repair.
        self.assertIn('Run exactly as shown: baton-v12-stack job close ', err)
        self.assertIn(' --instance ' + fresh + ' --participant ' + owner + ' --request-id ' + request, err)
        self.assertNotIn('upgrade-runtime', err)
        self.assertEqual(self.works(fresh)[self.second]['status'], 'open')
        self.stack(*close, '--participant', owner, '--request-id', request)
        self.assertEqual((self.works(fresh)[self.second]['status'], self.works(fresh)[self.second]['outcome']), ('closed', 'non-satisfying'))
        # Ruling 2 (option a): `job finish --message` of a parked loaded Job that never had a Run closes it
        # satisfied-elsewhere citing the owner's own statement, then archives it; no refusal loop. Review r2: a commit
        # on main naming the Job does not override the owner's message, and a refused finish retries as a FINISH.
        from tests.tools.release_fixture import git
        display = self.works(fresh)[self.first]['display_id']
        main = os.path.join(self.root, 'main-repository')
        os.makedirs(main)
        git(main, 'init', '-q', '-b', 'main')
        git(main, 'commit', '-q', '--allow-empty', '-m', 'Unrelated fix (' + display + ')')
        finish = ('job', 'finish', self.first, '--instance', fresh, '--repository', main, '--message', 'owner: done on the pilot')
        _, err = self.stack(*finish, '--rationale', 'another reason', expected=2)
        self.assertIn('give --message or --rationale, not both', err)
        request = str(uuid4())
        with self.assertRaises(command_errors.CommandRefusal) as raised:
            stack_command.main([*finish, '--participant', 'baton.approver-review', '--request-id', request])
        retry = raised.exception.exits[-1]['command']
        self.assertEqual(retry[-13:], ['job', 'finish', display, '--instance', fresh, '--participant', owner, '--request-id', request,
                                       '--repository', main, '--message', 'owner: done on the pilot'])
        self.assertEqual(self.works(fresh)[self.first]['status'], 'open')
        out, _ = self.stack(*finish, '--json')
        answer = json.loads(out)
        self.assertTrue(answer['archived'], out)
        self.assertEqual((answer['outcome'], answer['evidence_kind'], answer['stated_by']), ('satisfied-elsewhere', 'owner-statement', owner))
        finished = self.works(fresh)[self.first]
        self.assertEqual((finished['status'], finished['outcome']), ('closed', 'satisfied-elsewhere'))
        self.assertEqual(finished['delivery_evidence']['kind'], 'owner-statement')
        # The status row (the installed `status --json` as the TUI lists it) of this Run-less Job says whose statement
        # closed it.
        from tools import job_observation, job_tui, job_viewer, stack
        shown = io.StringIO()
        self.assertEqual(stack.main(['--instance', fresh, 'status', '--json', '--archive', 'all'], stream=shown), 0)
        view = job_tui.view_of(job_viewer.Snapshot(json.loads(shown.getvalue()), received_at=0, connected=True), archive='all')
        rows = {record.get('work_id'): job_observation.index_status(record, seen)[0] for _, seen, record in view.jobs}
        self.assertEqual(rows[self.first], 'SATISFIED ARCHIVED · owner statement (' + owner + ')', rows)
        # A statement attributed to anybody but the closing participant is refused (review r2 EDGE).
        _, err = self.stack('job', 'close', self.create('Stated', 'Said by someone', selector=fresh), '--instance', fresh, '--participant', owner, '--outcome',
                            'satisfied-elsewhere', '--evidence', 'baton.approver-review', '--evidence-kind', 'owner-statement',
                            '--rationale', 'said by someone else', '--request-id', str(uuid4()), expected=2)
        self.assertIn("is the closing participant's own", err)
        # Export carries it typed, with the message as its prose; a load of that file records it again.
        _, exported = self.export(fresh, 'finished.json')
        carried = next(job for job in exported['jobs'] if job['job_id'] == self.first)
        self.assertEqual((carried['outcome'], carried['rationale'], carried['evidence']),
                         ('satisfied-elsewhere', 'owner: done on the pilot', dict(kind='owner-statement', reference=owner)))
        import jsonschema
        jsonschema.validate(exported, json.loads(SCHEMA_FILE.read_text()))
        again = os.path.join(self.root, 'again-deployment')
        self.state = os.path.join(again, 'instance')
        self.persisted_identity(self.config['authority_uuid'])
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        third = instance.layout(self.state)['instance']
        self.load(third, os.path.join(self.root, 'finished.json'))
        self.assertEqual(self.works(third)[self.first]['delivery_evidence'], dict(kind='owner-statement', reference=owner,
                                                                                  schema='baton.v12.satisfied-elsewhere/1'))

    def test_an_owner_without_close_is_given_the_repair_then_the_close_as_argv(self):
        """08X: when the configured owner itself lacks close (an instance installed before this fix), the refusal
        carries the owner repair -- which adds exactly the missing grant -- and then the close, both as argv."""
        from tools import bootstrap, command_errors
        path, _ = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        self.load(fresh, path)
        owner = project_catalog._authenticate(instance.read(fresh), fresh).participant
        places = instance.layout(instance.read(fresh)['destination'])
        with Authority.open(places['authority_store']) as authority:
            authority.revoke_capability(owner, 'close', scope='scope:deployment')
        request = str(uuid4())
        argv = ['job', 'close', self.second, '--instance', fresh, '--outcome', 'cancelled', '--rationale', 'owner: no',
                '--participant', owner, '--request-id', request]
        with self.assertRaises(command_errors.CommandRefusal) as raised:
            stack_command.main(argv)
        exits = raised.exception.exits
        self.assertEqual([one['label'] for one in exits], ['Repair', 'Retry'])
        self.assertEqual(exits[0]['command'], bootstrap.owner_repair_argv(fresh))
        display = self.works(fresh)[self.second]['display_id']
        words = ['job', 'close', display, '--instance', fresh, '--participant', owner, '--request-id', request,
                 '--outcome', 'cancelled', '--rationale', 'owner: no']
        self.assertEqual(exits[1]['command'][-len(words):], words)
        out = io.StringIO()
        bootstrap.grant_owner(places, instance.read(fresh)['authority_uuid'], stream=out)
        self.assertEqual(out.getvalue(), 'owner     ' + owner + ' granted close in scope:deployment\n')
        self.stack(*argv)
        self.assertEqual(self.works(fresh)[self.second]['outcome'], 'cancelled')

    def test_a_job_created_on_a_fresh_install_is_disposed_of_by_the_owner_alone(self):
        """08X question 1: `job create` (as INSTALL documents it, on an instance that binds no Job) makes its Work in
        the deployment scope, and nothing but the bootstrap grants the owner close and approve there."""
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertEqual(authority.project_work(self.first)['scope'], 'scope:deployment')
            for capability in ('close', 'approve', 'integrate', 'start-phase', 'manage-work-labels'):
                self.assertTrue(authority.holds_capability(self.owner.participant, capability, scope='scope:deployment'), capability)
            for who in ('baton.approver-review', 'baton.verifier', 'baton.integrator', 'baton.approver'):
                self.assertFalse(authority.holds_capability(who, 'close', scope='scope:deployment'), who)

    def test_with_no_configured_owner_the_close_refusal_offers_no_repair(self):
        """08X review r1 EDGE: the repair adds nothing when no owner is configured, so it is not offered."""
        fresh = self.fresh_instance()
        work = self.create('Parked', 'Parked here', selector=fresh)
        inputs = Path(instance.layout(instance.read(fresh)['destination'])['install_inputs'])
        Path(inputs).write_text(json.dumps({k: v for k, v in json.loads(inputs.read_text()).items() if k != 'owner_participant'}))
        _, err = self.stack('job', 'close', work, '--instance', fresh, '--outcome', 'cancelled', '--rationale', 'no',
                            '--participant', 'baton.approver-review', '--request-id', str(uuid4()), expected=2)
        self.assertIn('configures no owner_participant', err)
        self.assertIn('no command grants close', err)
        self.assertNotIn('upgrade-runtime', err)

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
        # Loading an instance's own export back into it changes nothing.
        own, _ = self.export(fresh, 'own.json')
        out, _ = self.load(fresh, own)
        self.assertIn('0 loaded', out)
        # 084S: the source's Run-less Jobs hold no template, so a file naming one is other content, never added.
        _, err = self.load(self.selector, path, expected=2)
        self.assertIn('with other template than', err)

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
            self.assertEqual(set(job) - set(job_export.OPTIONAL_JOB_MEMBERS), set(job_export.JOB_MEMBERS))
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
        self.assertEqual(set(schema['$defs']['job']['properties']), set(job_export.JOB_MEMBERS + job_export.OPTIONAL_JOB_MEMBERS))
        from baton_v12.authority.core import INTAKE_OUTCOMES
        self.assertEqual(set(schema['$defs']['job']['properties']['outcome']['enum']) - {None}, set(INTAKE_OUTCOMES))
        # 08X: the carried evidence kinds, owner statements among them, are the schema's.
        self.assertEqual(tuple(schema['$defs']['job']['properties']['evidence']['oneOf'][1]['properties']['kind']['enum']),
                         job_export.CARRIED_EVIDENCE)

    # -- 084S: each Job's template -------------------------------------------------

    def with_templates(self, name, templates_by_job):
        path, exported = self.export(self.selector, name)
        for job in exported['jobs']:
            if job['job_id'] in templates_by_job:
                job['template'] = templates_by_job[job['job_id']]
        Path(path).write_text(json.dumps(exported))
        return path, exported

    def test_084S_an_entry_without_a_template_is_refused_naming_the_member(self):
        # Review r2: a missing member and a null one are named together, in the file's order.
        path, exported = self.export(self.selector, 'old.json')
        del next(job for job in exported['jobs'] if job['job_id'] == self.first)['template']
        next(job for job in exported['jobs'] if job['job_id'] == self.second)['template'] = None
        Path(path).write_text(json.dumps(exported))
        fresh = self.fresh_instance()
        _, err = self.load(fresh, path, expected=2)
        order = [job['job_id'] for job in exported['jobs'] if job['job_id'] in (self.first, self.second)]
        self.assertIn(' names no template for open Job ' + ', '.join(order) + ' (', err)
        self.assertIn('set each one\'s `template` member', err)
        self.assertIn('"template": "implementation-review/4"', err)
        self.assertIn('nothing was loaded', err)
        self.assertEqual(self.works(fresh), {})

    def test_084S_design_code_1_loads_as_design_code_2_and_is_recorded_on_the_job(self):
        path, exported = self.with_templates('dc1.json', {self.first: 'design-code/1', self.done: 'implementation-review/4'})
        fresh = self.fresh_instance()
        self.load(fresh, path)
        _, again = self.export(fresh, 'again.json')
        carried = {job['job_id']: job['template'] for job in again['jobs']}
        self.assertEqual((carried[self.first], carried[self.done], carried[self.second]),
                         ('design-code/2', 'implementation-review/4', self.NAMED))
        # The load recorded it on the Job, in the Job store's journal.
        with instance.read_stores(instance.read(fresh), incarnation='084S-test') as (authority, store):
            self.assertEqual(job_export.job_template(authority, store, self.first), 'design-code/2')
            self.assertEqual(store.operation_record(job_export.KIND_TEMPLATE + ':' + self.first)['kind'],
                             job_export.KIND_TEMPLATE)
        # The same file again changes nothing: its design-code/1 is read as the design-code/2 the Job holds.
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)

    def test_084S_a_template_neither_carried_nor_installed_refuses_naming_template_add(self):
        from tests.tools import test_template_command
        path, _ = self.with_templates('team.json', {self.first: 'drift-staged/1'})
        fresh = self.fresh_instance()
        _, err = self.load(fresh, path, expected=2)
        self.assertIn('names the template(s) drift-staged/1 (Job ' + self.first + '), which this instance neither '
                      'carries nor has installed', err)
        self.assertIn(shlex.join(command_errors.installed_argv(['template', 'add', '<file>', '--instance', fresh])), err)
        self.assertEqual(self.works(fresh), {})
        team = os.path.join(self.root, 'drift-staged-1.json')
        # 09H: 084B2b `template add` asks whether this instance's pool runs every stage; the fresh pool has no codex
        # worker, so the team's file names no review provider.
        document = test_template_command.drift()
        document['stages'][-1].pop('provider')
        Path(team).write_text(json.dumps(document))
        self.stack('template', 'add', team, '--instance', fresh)
        self.load(fresh, path)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(next(job for job in again['jobs'] if job['job_id'] == self.first)['template'], 'drift-staged/1')

    def test_084S_a_null_template_is_refused_naming_every_such_job(self):
        output = os.path.join(self.root, 'null.json')
        out, _ = self.stack('job', 'export', '--instance', self.selector, '--output', output)
        path, exported = output, json.loads(Path(output).read_text())
        opened = [job['job_id'] for job in exported['jobs'] if job['state'] == 'open']
        self.assertEqual(sorted(opened), sorted((self.first, self.second)))
        # Review r2, 09J (D5): the export's next step is the load with --template, naming the open Jobs it is for.
        (then,) = [line for line in out.splitlines() if line.startswith('next, ')]
        self.assertIn(' job load --input ' + output + ' --request-id NEW_UUID --template TEMPLATE', then)
        self.assertIn('TEMPLATE: the template the open Job(s) ' + ', '.join(opened) + ' run next', then)
        fresh = self.fresh_instance()
        request = str(uuid4())
        with self.assertRaises(job_export.LoadRefusal) as raised:
            stack_command.main(['job', 'load', '--instance', fresh, '--input', path, '--project', self.creation_project,
                                '--request-id', request])
        err = str(raised.exception)
        # 09J (D5): closed Jobs need no template; only the open ones are named, with --template as the exit.
        self.assertIn(' names no template for open Job ' + ', '.join(opened) + ' (', err)
        self.assertIn('--template T', err)
        self.assertIn('set each one\'s `template` member', err)
        self.assertIn('nothing was loaded', err)
        (exit,) = raised.exception.exits
        self.assertEqual(exit['label'], 'template')
        self.assertEqual(exit['fill'], ['<template>'])
        self.assertEqual(exit['command'][-12:], ['job', 'load', '--instance', fresh, '--input', path, '--request-id', request,
                                                 '--project', self.creation_project, '--template', '<template>'])
        self.assertEqual(self.works(fresh), {})
        # The exit, filled, loads: open Jobs take the template, closed Jobs record none.
        self.stack(*exit['command'][-12:-1], self.NAMED)
        _, again = self.export(fresh, 'again.json', fill=False)
        self.assertEqual({job['job_id']: job['template'] for job in again['jobs']},
                         {job['job_id']: self.NAMED if job['state'] == 'open' else None for job in exported['jobs']})

    # -- 09J (owner ruling D5 2026-12-23): closed Jobs need no template; --template names the open ones' -------------

    def test_09J_closed_jobs_with_a_null_template_load_and_record_none(self):
        path, exported = self.export(self.selector, 'closed.json', fill=False)
        for job in exported['jobs']:
            if job['state'] == 'open':
                job['template'] = self.NAMED
        Path(path).write_text(json.dumps(exported))
        closed = [job['job_id'] for job in exported['jobs'] if job['state'] == 'closed']
        self.assertTrue(closed)
        fresh = self.fresh_instance()
        out, _ = self.load(fresh, path)
        self.assertIn(str(len(exported['jobs'])) + ' loaded, 0 unchanged', out)
        self.assertEqual({w for w, row in self.works(fresh).items() if row['status'] == 'closed'}, set(closed))
        with instance.read_stores(instance.read(fresh), incarnation='09J-test') as (authority, store):
            for work in closed:
                self.assertIsNone(job_export.job_template(authority, store, work))
                self.assertIsNone(store.operation_record(job_export.KIND_TEMPLATE + ':' + work))
            self.assertEqual(job_export.job_template(authority, store, self.first), self.NAMED)
        # The same file again changes nothing (a closed Job's null matches the none it holds).
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)

    def test_09J_a_bound_request_replays_and_a_new_template_on_it_is_named(self):
        """Review r1: --template added to a request bound without it is named as the difference; a bound request
        replays without reading the installed templates again (an unreadable one does not block the replay)."""
        from baton_v12.job_manager import templates
        path, _ = self.export(self.selector, 'bound.json')
        fresh = self.fresh_instance()
        with_template, without = str(uuid4()), str(uuid4())
        first, _ = self.load(fresh, path, with_template, '--template', self.NAMED)
        self.load(fresh, path, without)
        _, err = self.load(fresh, path, without, '--template', self.NAMED, expected=2)
        self.assertIn('--template (not named when recorded, this command names ' + repr(self.NAMED) + ')', err)
        place = os.path.join(instance.read(fresh)['destination'], templates.INSTALLED_DIRECTORY)
        os.makedirs(place, exist_ok=True)
        Path(place, 'broken-1.json').write_text('not json')
        replayed, _ = self.load(fresh, path, with_template, '--template', self.NAMED)
        self.assertEqual(replayed, first, 'the same request id replays its first result')

    def test_09J_template_names_each_open_job_lacking_one_in_a_mixed_file(self):
        path, exported = self.export(self.selector, 'mixed.json', fill=False)
        by_id = {job['job_id']: job for job in exported['jobs']}
        by_id[self.first]['template'] = 'design-code/1'           # an open Job naming its own keeps it
        del by_id[self.second]['template']                        # an open Job without the member takes --template
        by_id[self.done]['template'] = 'implementation-review/2'  # a closed Job naming one keeps it
        Path(path).write_text(json.dumps(exported))
        fresh = self.fresh_instance()
        _, err = self.load(fresh, path, expected=2)
        self.assertIn(' names no template for open Job ' + self.second + ' (', err)
        self.assertNotIn(self.first + ' (', err.split('names no template', 1)[1])
        self.assertEqual(self.works(fresh), {})
        request = str(uuid4())
        first, _ = self.load(fresh, path, request, '--template', 'implementation-review/3')
        self.assertIn(str(len(exported['jobs'])) + ' loaded, 0 unchanged', first)
        _, again = self.export(fresh, 'again.json', fill=False)
        carried = {job['job_id']: job['template'] for job in again['jobs']}
        self.assertEqual(carried, {work: {self.first: 'design-code/2', self.second: 'implementation-review/3',
                                          self.done: 'implementation-review/2'}.get(work) for work in by_id})
        # Replay: the same request id with the same --template replays its first result and changes nothing.
        before = self.works(fresh)
        replayed, _ = self.load(fresh, path, request, '--template', 'implementation-review/3')
        self.assertEqual(replayed, first, 'the same request id replays its first result')
        self.assertEqual(self.works(fresh), before)
        # The same id with another --template is other arguments, naming it; nothing changes.
        _, err = self.load(fresh, path, request, '--template', 'implementation-review/4', expected=2)
        self.assertRegex(err, 'already bound to `job load` with other arguments: .*--template')
        self.assertEqual(self.works(fresh), before)
        # A fresh request with the same --template: every Job is already there, unchanged.
        out, _ = self.load(fresh, path, None, '--template', 'implementation-review/3')
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)

    def test_09J_a_template_no_template_list_names_is_refused_naming_the_list(self):
        from baton_v12.job_manager import research, templates
        path, _ = self.export(self.selector, 'bad.json', fill=False)
        fresh = self.fresh_instance()
        for bad in ('team-review/9', research.TEMPLATE):
            with self.assertRaises(job_export.LoadRefusal) as raised:
                stack_command.main(['job', 'load', '--instance', fresh, '--input', path, '--project', self.creation_project,
                                    '--request-id', str(uuid4()), '--template', bad])
            err = str(raised.exception)
            self.assertIn(shlex.join(['--template', bad]) + ' is no template of this instance; it is one `template list` names ('
                          + ', '.join(sorted(templates.BUILTINS)) + ')', err)
            self.assertIn('nothing was loaded', err)
            (exit,) = raised.exception.exits
            self.assertEqual((exit['label'], exit['command'][-4:]), ('list', ['template', 'list', '--instance', fresh]))
        # Review r1: a T that is no NAME/N at all, or a bare name, is refused the same way, carrying the list.
        for bad in ('not a template', 'implementation-review'):
            with self.assertRaises(job_export.LoadRefusal) as raised:
                stack_command.main(['job', 'load', '--instance', fresh, '--input', path, '--project', self.creation_project,
                                    '--request-id', str(uuid4()), '--template', bad])
            self.assertIn(shlex.join(['--template', bad]) + ' is no template of this instance; it is one `template list` names (',
                          str(raised.exception))
            (exit,) = raised.exception.exits
            self.assertEqual((exit['label'], exit['command'][-4:]), ('list', ['template', 'list', '--instance', fresh]))
        self.assertEqual(self.works(fresh), {})

    def test_09J_the_load_words_keep_an_operand_that_begins_with_a_dash(self):
        """Review r1: `--project=-release` (a valid project name) stays one word in the rerun, so it parses back."""
        words = job_export._load_words('/i/instance.json', '-jobs.json', 'R', '-release', 'implementation-review/4')
        self.assertEqual(words, ['job', 'load', '--instance', '/i/instance.json', '--input=-jobs.json', '--request-id', 'R',
                                 '--project=-release', '--template', 'implementation-review/4'])
        parsed = job_export._load_parser('job load').parse_args(words[2:])
        self.assertEqual((parsed.input, parsed.project, parsed.template), ('-jobs.json', '-release', 'implementation-review/4'))

    def test_084S_a_built_in_name_this_release_lacks_is_never_offered_template_add(self):
        path, _ = self.with_templates('999.json', {self.first: 'implementation-review/999'})
        _, err = self.load(self.fresh_instance(), path, expected=2)
        self.assertIn('implementation-review/999 (Job ' + self.first + '), a built-in template this release does not '
                      'carry', err)
        self.assertNotIn('template add', err)

    def test_084S_the_schema_pattern_admits_what_load_admits(self):
        from baton_v12.job_manager import research
        schema = json.loads(SCHEMA_FILE.read_text())
        pattern = schema['$defs']['job']['properties']['template']['pattern']
        for good in ('implementation-review/4', 'ab/1', 'a' * 48 + '/12', research.TEMPLATE):
            self.assertRegex(good, pattern)
            self.assertEqual(job_export._template_of(good, 'w'), good)
        for bad in ('a/1', 'a' * 49 + '/1', 'Ab/1', 'ab/0', 'ab'):
            self.assertNotRegex(bad, pattern)
            with self.assertRaises(job_export.LoadRefusal):
                job_export._template_of(bad, 'w')

    def test_084S_the_template_is_the_latest_selected_runs_manual_included(self):
        """Review r1 #4/#5: the Runs are the Authority's Run selection (a refused reservation is none, so it never
        counts), the latest with a template wins; a MANUAL Run's is `research.TEMPLATE`; a retry reads its origin's;
        a creation interrupted before its row reads its retained request; with no Run, the template a load recorded."""
        from baton_v12.job_manager import cost_tier, creation, creation_requests, request_acceptance, research, stage_roles
        created = {'origin-1': 'baton.v12.job-template.implementation-review/2', 'run-3': 'team-review/1'}
        def runs(*ids):
            return mock.Mock(job_runs=lambda work: dict(history=[dict(job_id=one) for one in ids]))
        with mock.patch.object(request_acceptance, 'is_manual_request', side_effect=lambda store, run: run == 'manual-1'), \
                mock.patch.object(stage_roles, 'origin_job', side_effect=lambda store, run: 'origin-1' if run == 'retry-1' else None), \
                mock.patch.object(creation, 'template_version_of', side_effect=lambda store, run: created.get(run)), \
                mock.patch.object(creation_requests, 'retained_request', side_effect=lambda store, run: dict(
                    request=dict(template='baton.v12.job-template.implementation-review/3')) if run == 'pending-1' else None), \
                mock.patch.object(cost_tier, 'committed_result', return_value=dict(template='design-code/2')):
            store = object()
            self.assertEqual(job_export.job_template(runs('retry-1'), store, 'W'), 'implementation-review/2')
            self.assertEqual(job_export.job_template(runs('retry-1', 'manual-1'), store, 'W'), research.TEMPLATE)
            self.assertEqual(job_export.job_template(runs('manual-1', 'run-3'), store, 'W'), 'team-review/1')
            self.assertEqual(job_export.job_template(runs('pending-1'), store, 'W'), 'implementation-review/3')
            self.assertEqual(job_export.job_template(runs('run-3', 'unknown'), store, 'W'), 'team-review/1')
            self.assertEqual(job_export.job_template(runs(), store, 'W'), 'design-code/2')
        self.assertIsNone(job_export.job_template(runs(), None, 'W'))

    def test_084S_a_refused_reservation_is_no_run_and_never_names_the_template(self):
        """Review r1 #4: the reservation a refused `job schedule` leaves (`intended`, no Run selection,
        test_job_capture_command 834-844) does not override the template a load recorded."""
        from baton_v12.job_manager import creation
        path, exported = self.with_templates('r.json', {self.second: 'implementation-review/2'})
        fresh = self.fresh_instance()
        self.load(fresh, path)
        with instance.read_stores(instance.read(fresh), incarnation='084S-test') as (authority, store):
            self.assertEqual(authority.job_runs(self.second)['history'], [])
            with mock.patch.object(creation, 'template_version_of', return_value='baton.v12.job-template.design-code/2'):
                self.assertEqual(job_export.job_template(authority, store, self.second), 'implementation-review/2')

    def test_084S_a_template_that_is_no_name_and_number_is_refused(self):
        path, _ = self.with_templates('bad.json', {self.first: 'implementation review'})
        _, err = self.load(self.fresh_instance(), path, expected=2)
        self.assertIn(self.first + ') template: ', err)
        self.assertIn('nothing was loaded', err)

    def test_084S_an_interrupted_template_record_is_completed_by_its_own_load(self):
        from baton_v12.contracts import ContractRefusal
        path, exported = self.with_templates('t.json', {self.second: 'implementation-review/2'})
        fresh = self.fresh_instance()
        first = str(uuid4())
        with mock.patch.object(job_export, '_record_templates',
                               side_effect=ContractRefusal('refused', 'precondition', 'the Job store is busy')):
            _, err = self.load(fresh, path, first, expected=2)
        self.assertIn('recording their tiers, kinds, templates and archives failed', err)
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'was recorded by the load ' + first + r', which did not finish recording its .*template')
        self.load(fresh, path, first)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(next(job for job in again['jobs'] if job['job_id'] == self.second)['template'],
                         'implementation-review/2')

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
        self.assertIn(str(len(exported['jobs'])) + ' Jobs were loaded, but recording their tiers, kinds, templates and archives failed', err)
        self.assertIn('rerun this same command to complete them: baton-v12-stack job load --instance ' + fresh, err)
        self.assertNotIn('nothing was loaded', err)
        # Another request never completes it, and names the load that must.
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'was recorded by the load ' + first + ', which did not finish recording its [a-z, ]*template; complete it '
                         'by rerunning that load: baton-v12-stack job load .*--request-id ' + first)
        # Another file is not that load's: its tier differs from what the interrupted load asked, so the ordinary fix.
        changed = json.loads(Path(path).read_text())
        tiered = next(job for job in changed['jobs'] if job['tier'] is not None)
        tiered['tier'] += 1
        other = os.path.join(self.root, 'changed.json')
        Path(other).write_text(json.dumps(changed))
        def ordinary_clash():
            _, err = self.load(fresh, other, expected=2)
            # 084S: before the interrupted load finishes, an earlier Job's unrecorded template may clash first.
            self.assertRegex(err, 'already holds Job .* with other (tier|template)')
            self.assertNotIn('was recorded by the load', err)
        ordinary_clash()
        self.load(fresh, path, first)
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(again['jobs'], exported['jobs'])
        # The load finished: a changed file after it is an ordinary clash too (the reviewer's reproduction).
        ordinary_clash()
        # A Job made here without a tier is never given one by a load.
        native = json.loads(Path(path).read_text())
        target = next(job for job in native['jobs'] if job['job_id'] == self.done)
        target['tier'] = 3
        # 084S: that Job alone, so no other Job's unrecorded template clashes first.
        Path(path).write_text(json.dumps(dict(native, jobs=[target])))
        _, err = self.load(self.selector, path, expected=2)
        self.assertRegex(err, 'already holds Job .*' + self.done + '.* with other tier')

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
        # 09J (D5): the Run-less open Jobs take --template; the printed blank is filled with the template they run next.
        self.assertEqual(argv[argv.index('--template') + 1], job_export.TEMPLATE_FILL)
        argv = [self.NAMED if word == job_export.TEMPLATE_FILL else word for word in argv]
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
        """Review r3 D: load checks a tier as `job create` does (the one owner scale). R144 (084T): that scale is the
        instance's tier map (`pool set-tier`); with none yet any tier is accepted, so the fresh instance maps tiers 1
        and 2 first. A tier it does not serve refuses the load naming the Job, and (R144, owner rule 2026-12-21)
        the CLI prints the `pool set-tier` that maps it, whole; once mapped, load and create both accept it."""
        path, exported = self.export(self.selector, 'jobs.json')
        target = next(job for job in exported['jobs'] if job['job_id'] == self.first)
        target['tier'] = 5
        Path(path).write_text(json.dumps(exported))
        fresh = self.fresh_instance()
        for tier, pair in (('1', 'claude-sonnet-5-5@medium'), ('2', 'claude-opus-5-5@high')):
            self.stack('pool', 'set-tier', 'claude', tier, pair, '--reported-identity', pair.split('@')[0], '--instance', fresh)
        _, err = self.load(fresh, path, expected=2)
        self.assertIn('Job ' + self.first + ': --tier 5 is a tier no provider', err)
        self.assertIn(shlex.join(command_errors.installed_argv(['pool', 'set-tier', '<provider>', '5', '<model>@<level>',
                                                                '--reported-identity', '<identity>', '--instance', fresh])),
                      err.splitlines()[-1])
        self.assertEqual(self.works(fresh), {})
        self.stack('pool', 'set-tier', 'claude', '5', 'claude-opus-5-5@max', '--reported-identity', 'claude-opus-5-5',
                   '--instance', fresh)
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
        (Authority schema 12, Job store schema 19; this fixture fails, and needs a frozen store, once they change).
        Job 09C: this release writes Job store schema 20 (084L), so the fixture's Job store is turned back into the
        schema the previous release wrote (`as_schema_19`)."""
        import sqlite3
        selected = instance.read(self.selector)
        as_schema_19(selected['job_store'])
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
        from baton_v12.contracts import ContractRefusal
        self.earlier_release()
        before = self.snapshot()
        # Job 09C: only `job export` widens the shared read-only opener to schema 19; every other reader refuses it.
        with self.assertRaisesRegex(ContractRefusal, "is schema '19', an older format"):
            with instance.read_stores(instance.read(self.selector), incarnation='test'):
                pass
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

    # -- Job 08Y (owner ruling 2026-12-21, superseding 06C's "archive visibility not carried"): an archived closed Job
    # exports `archived_at` and loads archived at that time, through the archive owner; nothing else changes. -------

    def archive(self, work, verb='archive', selector=None):
        self.stack('job', verb, work, '--instance', selector or self.selector, '--request-id', str(uuid4()))

    def archived(self, selector):
        """`{work_id: (archived, recorded_at)}` as the status projection reads it (the Job store's journal)."""
        with instance.read_stores(instance.read(selector), incarnation='test') as (_, store):
            return {work: (receipt['archived'], receipt['recorded_at']) for work, receipt in job_export.archives(store).items()}

    def status_json(self, selector, *argv):
        """The installed `status --json` document."""
        from tests.tools.test_terminal_job_archive import installed_command
        code, out, err = installed_command('status', '--instance', selector, '--json', *argv)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def status_archived(self, selector):
        """`{work_id: (archived, its archive time or None)}` of the status document's `job_rows`, archived ones included."""
        return {row['work_id']: (row['archived'], (row['archive_receipt'] or {}).get('recorded_at'))
                for row in self.status_json(selector, '--archive', 'all')['job_rows']}

    def archive_some(self):
        """`done` archived; `dropped` archived then restored (visible, so not carried). The source's receipts."""
        self.archive(self.done)
        self.archive(self.dropped)
        self.archive(self.dropped, 'restore')
        return self.archived(self.selector)

    def test_an_archived_closed_job_exports_and_loads_archived_with_its_time(self):
        source = self.archive_some()
        path, exported = self.export(self.selector, 'jobs.json')
        by_id = {job['job_id']: job for job in exported['jobs']}
        self.assertEqual({work for work, job in by_id.items() if 'archived_at' in job}, {self.done})
        self.assertEqual(by_id[self.done]['archived_at'], source[self.done][1])
        self.assertEqual(source[self.dropped][0], False)
        fresh = self.fresh_instance()
        out, _ = self.load(fresh, path)
        self.assertRegex(out, 'loaded closed, archived Job .*' + self.done)
        # The printed command, run as printed, lists the archived loaded Job (r2: the text view omits Jobs with no Run).
        import shlex
        from tests.tools.test_terminal_job_archive import installed_command
        printed = shlex.split(re.search(r'unchanged; (.*) lists them', out).group(1))
        self.assertEqual(printed[1:], ['status', '--instance', fresh, '--archive', 'all', '--json'])
        code, said, err = installed_command(*printed[1:])
        self.assertEqual(code, 0, err)
        self.assertIn(self.done, {row['work_id'] for row in json.loads(said)['job_rows'] if row['archived']})
        self.assertEqual(self.archived(fresh), {self.done: (True, by_id[self.done]['archived_at'])})
        rows = self.status_archived(fresh)
        self.assertEqual(rows[self.done], (True, by_id[self.done]['archived_at']))
        self.assertEqual({work for work, (archived, _) in rows.items() if archived}, {self.done})
        hidden = self.status_json(fresh)
        for member in ('works', 'job_rows'):
            self.assertNotIn(self.done, {row['work_id'] for row in hidden[member]}, 'the default view hides it')
        _, again = self.export(fresh, 'again.json')
        self.assertEqual(again['jobs'], exported['jobs'])
        # Review r1: the owner's later restore of a loaded archive takes effect.
        self.archive(self.done, 'restore', fresh)
        self.assertEqual(self.status_archived(fresh)[self.done][0], False)
        shown = self.status_json(fresh)
        for member in ('works', 'job_rows'):
            self.assertIn(self.done, {row['work_id'] for row in shown[member]})

    def test_reloading_changes_nothing_and_the_same_request_replays(self):
        self.archive_some()
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        request = str(uuid4())
        first, _ = self.load(fresh, path, request)
        before = (self.works(fresh), self.archived(fresh))
        self.assertEqual(self.load(fresh, path, request)[0], first)
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)
        self.assertEqual((self.works(fresh), self.archived(fresh)), before)
        # Another archive time is other content: refused, nothing changed.
        moved = json.loads(Path(path).read_text())
        next(job for job in moved['jobs'] if job['job_id'] == self.done)['archived_at'] = '2020-01-01T00:00:00.000Z'
        Path(path).write_text(json.dumps(moved))
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'already holds Job .*' + self.done + '.* with other archived_at')
        self.assertEqual((self.works(fresh), self.archived(fresh)), before)
        # Review r1 EDGE: a file written before `archived_at` matches the archived Job, as before.
        for job in moved['jobs']:
            job.pop('archived_at', None)
        Path(path).write_text(json.dumps(moved))
        out, _ = self.load(fresh, path)
        self.assertIn('0 loaded, ' + str(len(exported['jobs'])) + ' unchanged', out)
        self.assertEqual((self.works(fresh), self.archived(fresh)), before)

    def test_an_interrupted_mirror_is_finished_by_rerunning_the_same_load(self):
        self.archive_some()
        from unittest import mock
        from baton_v12.contracts import ContractRefusal
        from baton_v12.job_manager import job_archive
        path, _ = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        request = str(uuid4())
        with mock.patch.object(job_archive, 'mirror', side_effect=ContractRefusal('refused', 'precondition', 'busy')):
            _, err = self.load(fresh, path, request, expected=2)
        self.assertIn('recording their tiers, kinds, templates and archives failed', err)
        self.assertEqual(self.archived(fresh), {})
        _, err = self.load(fresh, path, expected=2)
        self.assertRegex(err, 'was recorded by the load ' + request + ', which did not finish recording its archived_at')
        self.load(fresh, path, request)
        self.assertEqual(set(self.archived(fresh)), {self.done})

    def test_a_file_without_archived_at_loads_as_before(self):
        self.archive_some()
        from baton_v12.authority.job_load import jobs_sha256
        path, exported = self.export(self.selector, 'jobs.json')
        for job in exported['jobs']:
            job.pop('archived_at', None)
        Path(path).write_text(json.dumps(exported, ensure_ascii=False))
        fresh = self.fresh_instance()
        out, _ = self.load(fresh, path, None, '--json')
        self.assertEqual(json.loads(out)['jobs_sha256'], jobs_sha256(exported['jobs']))
        self.assertNotIn('archive', json.dumps(json.loads(out)['loaded']))
        self.assertEqual(self.archived(fresh), {})
        self.assertFalse(any(archived for archived, _ in self.status_archived(fresh).values()))
        self.assertEqual(self.works(fresh)[self.done]['status'], 'closed')

    def test_093_an_archived_open_job_without_a_terminal_run_loads_open_and_archived(self):
        """093 (owner 2026-12-22, "we want to carry over archive", superseding 08Y's "an open Job never loads archived"):
        the archive is carried whatever the close state. An open Job with no Run (so no recorded integration to close
        it on) keeps open, loads parked and archived at its source time; an archive time is still a durable instant."""
        self.archive_some()
        path, exported = self.export(self.selector, 'jobs.json')
        fresh = self.fresh_instance()
        opened = json.loads(Path(path).read_text())
        next(job for job in opened['jobs'] if job['job_id'] == self.first)['archived_at'] = '2026-12-21T00:00:00.000Z'
        Path(path).write_text(json.dumps(opened))
        # Review r1 EDGE: an archive time is a durable instant, checked before anything is written.
        timed = json.loads(Path(path).read_text())
        next(job for job in timed['jobs'] if job['job_id'] == self.done)['archived_at'] = 'yesterday'
        Path(path + '.timed').write_text(json.dumps(timed))
        _, err = self.load(fresh, path + '.timed', expected=2)
        self.assertRegex(err, self.done + r'\) archived_at is .*yesterday.*0000-00-00T00:00:00.000Z; nothing was loaded')
        self.assertEqual(self.works(fresh), {})
        out, _ = self.load(fresh, path)
        self.assertRegex(out, 'loaded parked, archived Job .*' + self.first)
        self.assertEqual(self.works(fresh)[self.first]['status'], 'open')
        self.assertEqual(self.archived(fresh)[self.first], (True, '2026-12-21T00:00:00.000Z'))
        self.assertEqual(self.status_archived(fresh)[self.first], (True, '2026-12-21T00:00:00.000Z'))
        # It exports again open and archived, exactly as loaded.
        _, again = self.export(fresh, 'again.json')
        carried = next(job for job in again['jobs'] if job['job_id'] == self.first)
        self.assertEqual((carried['state'], carried['archived_at']), ('open', '2026-12-21T00:00:00.000Z'))

    # -- 092 M6 (Job 0AA): conversation Jobs carry their mail ------------------------------------------------------

    def test_092_a_parked_conversation_job_carries_its_mail_and_loads_with_template(self):
        """A parked conversation Job (never had a Run) exports a null template and its `mail-<thread>` thread with
        each post's record line; the load needs `--template` for it, and on the new instance the records are where
        `mail receive` and `mail send` look for them, so a message already recorded is never recorded twice."""
        from baton_v12 import mail
        work = self.create('Export format', 'Subject: Export format', '--label', 'mail', '--label', 'later')
        sent = mail_conversation(self, work, self.owner, ('parked-q1', 'in'), ('parked-q2', 'in'), ('parked-a1', 'out'))
        name = mail.thread_name(sent[0]['thread_id'])
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            before = mail.records(authority.work_discussion(work))[name]
        # The reply answers the second question only (`in_reply_to` names the message before it): one is for us.
        self.assertEqual(mail.turn(before)['for_us'], [sent[0]['message_id']])
        path, exported = self.export(self.selector, 'conversation.json', fill=False)
        (job,) = [one for one in exported['jobs'] if one['job_id'] == work]
        self.assertEqual((job['state'], job['template'], job['labels']), ('open', None, ['later', 'mail']))
        self.assertEqual([one['name'] for one in job['threads']], [name])
        self.assertEqual([mail.post_record(one['thread'], one['body']) for one in job['messages']], before)
        # Each post whole: its record line, header and body, exactly as `mail receive` / `mail send` wrote it.
        texts = [mail.post_text(one, direction) for one, direction in zip(sent, ('in', 'in', 'out'))]
        self.assertEqual([one['body'] for one in job['messages']], texts)
        fresh = self.fresh_instance()
        _, err = self.load(fresh, path, expected=2)
        self.assertIn(work, err.split(' names no template for open Job ', 1)[1].split(' (', 1)[0])
        self.assertEqual(self.works(fresh), {})
        self.load(fresh, path, None, '--template', self.NAMED)
        self.assertEqual((self.works(fresh)[work]['status'], self.works(fresh)[work]['phase']), ('open', 'parked'))
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertEqual(authority.work_of_thread(name), [work])
            self.assertEqual(mail.records(authority.work_discussion(work))[name], before)
            self.assertEqual([one['body'] for one in authority.work_discussion(work, name)['posts']], texts)
            for one, direction in zip(sent, ('in', 'in', 'out')):
                self.assertEqual(mail.recorded(authority, one['thread_id'], one['message_id'], direction)[0], work)
        _, again = self.export(fresh, 'again.json', fill=False)
        self.assertEqual(next(one for one in again['jobs'] if one['job_id'] == work)['template'], self.NAMED)


def mail_conversation(case, work, owner, *messages):
    """One mail thread on WORK, each (seed, direction) recorded as `mail receive` (in) and `mail send` (out) record
    it (`test_mail_running_job.Posting`); each message answers the one before it. The envelopes."""
    from tests.tools import test_mail_running_job as running
    held = []
    with Authority.open(case.owned['authority_store']) as authority:
        for seed, direction in messages:
            document = running.message(seed, 'Body of ' + seed, direction=direction,
                                       replies=[one['message_id'] for one in held[-1:]])
            running.Posting.record_mail(case, authority, work, document, direction, owner=owner)
            held.append(document)
    return held


class ManualRunTemplate(job_manager_fixtures.JobManagerCase):
    """084S review r2 #5: a MANUAL Run's template, with the request id (its Authority Run) distinct from the MANUAL
    document's job id, through the real admission (`fixtures.admitted_manual`, `request_acceptance.create_manual`)."""

    def test_a_manual_run_is_resolved_through_its_accepted_request(self):
        from baton_v12.job_manager import request_acceptance, research
        store = self.store()
        job_manager_fixtures.admitted_manual(store, 'study', dict(scope=['docs'], wall_seconds=100))
        run = request_acceptance.manual_binding(store, 'study')['request_id']
        self.assertNotEqual(run, 'study')
        self.assertEqual(job_export.run_template(store, run), research.TEMPLATE)
        self.assertIsNone(job_export.run_template(store, 'study'))
        self.assertIsNone(job_export.run_template(store, str(uuid4())))


class LoadedJobsSchedule(test_connected_creation.ConnectedCreationCase):
    """096 (Drift, 12.14.4): a Job exported by ANOTHER Authority and loaded here keeps its full ID -- that
    Authority's prefix -- and is scheduled under it; this Authority's own load record is what makes that Work its
    own. A Work id with a foreign prefix this Authority never recorded is still refused, with the prefix rule's own
    words."""

    OTHER_AUTHORITY = 'f0e1d2c3' + '4' * 24
    NAMED = ExportAndLoad.NAMED
    named = ExportAndLoad.named
    capture_pair = test_job_capture_command.ParkedCreateAndRevise.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    schedule_argv = test_parked_work_nomination.NominationCase.schedule_argv
    display = test_parked_work_nomination.NominationCase.display
    stack = ExportAndLoad.stack
    create = ExportAndLoad.create
    export = ExportAndLoad.export
    load = ExportAndLoad.load

    def setUp(self):
        super().setUp()
        here = self.state
        # THE SOURCE: an instance of its own Authority, holding two Jobs (the second requires the first).
        self.state = os.path.join(self.root, 'other-authority', 'instance')
        self.persisted_identity(self.OTHER_AUTHORITY)
        # The fixture's worker documents are sealed over `config['authority_uuid']`, so the source's are sealed
        # over its own Authority while it is installed.
        from baton_v12.contracts import digest
        sealed = dict(self.config['input_manifest'], work_ref=dict(authority_uuid=self.OTHER_AUTHORITY,
                                                                   work_id=self.OTHER_AUTHORITY[:8] + '-W1'))
        sealed.pop('manifest_digest')
        sealed['manifest_digest'] = digest(sealed)
        with mock.patch.dict(self.config, authority_uuid=self.OTHER_AUTHORITY, input_manifest=sealed):
            self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        source = instance.layout(self.state)['instance']
        self.assertEqual(instance.read(source)['authority_uuid'], self.OTHER_AUTHORITY)
        first = self.create('Loaded first', 'Carried over and scheduled', selector=source)
        second = self.create('Loaded second', 'Needs the first', selector=source)
        self.stack('job', 'prerequisite', 'add', second, '--instance', source, '--requires', first,
                   '--request-id', str(uuid4()))
        self.path, self.exported = self.export(source, 'other-authority.json')
        self.assertEqual(self.exported['source_authority_uuid'], self.OTHER_AUTHORITY)
        # THE TARGET: this test's own instance, a different Authority, which loads the file and schedules.
        self.state = here
        self.installed(jobs=[], line_declared_base='a' * 40, canonical_target_id='target-1')
        self.selector = instance.layout(self.state)['instance']
        self.assertNotEqual(self.owned['authority_uuid'], self.OTHER_AUTHORITY)
        self.first, self.second = first, second

    def loaded(self):
        """The two Jobs, by their roles, loaded here under their full IDs, into a fresh instance (as an upgrade
        does: export, fresh install, load) before anything is captured here, so they keep their display IDs."""
        self.load(self.selector, self.path)
        self.capture_pair()
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            for work in (self.first, self.second):
                self.assertTrue(work.startswith(self.OTHER_AUTHORITY[:8] + '-W'), work)
                self.assertIsNotNone(authority.work_loaded_by(work))
        return self.first, self.second

    def schedule(self, work):
        out, _ = self.stack(*self.schedule_argv(self.display(work)))
        return json.loads(out)

    def test_a_loaded_job_is_scheduled_under_its_full_id_and_its_run_is_created(self):
        first, second = self.loaded()
        self.assertEqual(self.schedule(first)['job_id'], self.job)
        # 084S: the export now carries the template its Run was created from (the latest Run's).
        from baton_v12.job_manager import templates
        argv = self.schedule_argv(self.display(first))
        named = templates.short_name(templates.version_named(argv[argv.index('--template') + 1]))
        _, exported = self.export(self.selector, 'scheduled.json')
        carried = {job['job_id']: job['template'] for job in exported['jobs']}
        self.assertEqual((carried[first], carried[second]), (named, ExportAndLoad.NAMED))
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            selection = authority.work_selection(first)['selection']
            self.assertEqual((selection['work_id'], selection['job_id']), (first, self.job))
            self.assertEqual(authority.job_runs(first)['selected_job_id'], self.job)
            # The loaded edge between the two loaded Jobs is kept.
            self.assertEqual([edge['requires'] for edge in authority.prerequisites(second)['edges']], [first])

    def test_a_new_job_requires_a_loaded_one(self):
        first, _ = self.loaded()
        new = self.create('New here', 'Needs the loaded one')
        self.assertTrue(new.startswith(self.owned['authority_uuid'][:8] + '-W'))
        self.stack('job', 'prerequisite', 'add', new, '--instance', self.selector, '--requires', first,
                   '--request-id', str(uuid4()))
        out, _ = self.stack('job', 'prerequisites', new, '--instance', self.selector)
        self.assertEqual([one['work_id'] for one in json.loads(out)['prerequisites']], [first])
        self.assertEqual(self.schedule(first)['job_id'], self.job)
        # The new Job's prerequisite now names the loaded Job's Run, and is not yet done.
        out, _ = self.stack('job', 'prerequisites', new, '--instance', self.selector)
        read = json.loads(out)
        self.assertEqual([(one['work_id'], one['job_id']) for one in read['prerequisites']], [(first, self.job)])
        self.assertFalse(read['ready'])

    def test_a_never_recorded_foreign_work_id_is_refused_with_the_original_message(self):
        """Drift's own refusal, word for word, for a Work this Authority never recorded (here: the source's Job
        before any load)."""
        from baton_v12.authority import Refusal
        self.capture_pair()
        with Authority.open(self.owned['authority_store']) as authority:
            capture = dict(authority.work_capture(self.captures[0]['work_id']), work_id=self.first)
            with self.assertRaises(Refusal) as refused:
                authority.reserve_work_job(self.owner, capture=capture, source=self.source, job_id=str(uuid4()),
                                           request_digest='sha256:' + '0' * 64, route='baton.impl', producers=['baton.impl'])
            self.assertIsNone(authority.work_selection(self.captures[0]['work_id']))
            here = authority.authority_uuid
        self.assertEqual(str(refused.exception), "a Job's input manifest on its own Work Work reference names Work '"
                         + self.first + "', which does not carry the prefix of authority '" + here + "'")

    fresh_instance = ExportAndLoad.fresh_instance
    works = ExportAndLoad.works

    def test_092_a_scheduled_conversation_job_carries_its_runs_template_and_its_mail(self):
        """092 M6 (Job 0AA): a conversation Job that was scheduled exports its Run's template beside its mail, so the
        load needs no `--template` for it, and its records arrive intact."""
        from baton_v12 import mail
        from baton_v12.job_manager import templates
        first, second = self.loaded()
        owner = project_catalog._authenticate(instance.read(self.selector), self.selector)
        sent = mail_conversation(self, first, owner, ('scheduled-q1', 'in'), ('scheduled-a1', 'out'))
        name = mail.thread_name(sent[0]['thread_id'])
        argv = self.schedule_argv(self.display(first))
        named = templates.short_name(templates.version_named(argv[argv.index('--template') + 1]))
        self.assertEqual(self.schedule(first)['job_id'], self.job)
        path, exported = self.export(self.selector, 'scheduled-conversation.json', fill=False)
        by_id = {job['job_id']: job for job in exported['jobs']}
        # The never-scheduled Job keeps the template its own load recorded; the scheduled one carries its Run's.
        self.assertEqual((by_id[first]['template'], by_id[second]['template']), (named, ExportAndLoad.NAMED))
        self.assertEqual([one['name'] for one in by_id[first]['threads']], [name])
        texts = [mail.post_text(one, direction) for one, direction in zip(sent, ('in', 'out'))]
        self.assertEqual([one['body'] for one in by_id[first]['messages']], texts)
        # This fixture keeps its Run id as `self.job`, over the installer fixture's `job()` that an install calls.
        self.__dict__.pop('job')
        fresh = self.fresh_instance()
        # Only the never-scheduled Jobs this instance captured (`capture_pair`) need --template; the conversation Job
        # names its own.
        _, err = self.load(fresh, path, expected=2)
        unnamed = err.split(' names no template for open Job ', 1)[1].split(' (', 1)[0].split(', ')
        self.assertEqual(sorted(unnamed), sorted(job['job_id'] for job in exported['jobs'] if job['template'] is None))
        self.assertNotIn(first, unnamed)
        out, _ = self.load(fresh, path, None, '--template', ExportAndLoad.NAMED)
        self.assertIn(str(len(exported['jobs'])) + ' loaded, 0 unchanged', out)
        self.assertEqual(self.works(fresh)[first]['phase'], 'parked')
        _, again = self.export(fresh, 'again.json', fill=False)
        carried = {job['job_id']: job['template'] for job in again['jobs']}
        self.assertEqual((carried[first], carried[second]), (named, ExportAndLoad.NAMED))
        with Authority.open_readonly(self.owned['authority_store']) as authority:
            self.assertEqual(authority.work_of_thread(name), [first])
            self.assertEqual([one['body'] for one in authority.work_discussion(first, name)['posts']], texts)
            self.assertEqual(mail.recorded(authority, sent[0]['thread_id'], sent[0]['message_id'], 'in')[0], first)
