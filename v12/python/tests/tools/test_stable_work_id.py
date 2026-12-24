"""The stable compact Work ID at the production boundary, with real stores.

ONE STORY, PROVED END TO END on the installed fixtures the nomination suite
already runs: a newly captured Work carries a compact operator-facing Work ID
from capture; threads, discussion, tags and labels attach to it BY that ID
while it is parked and before any Job exists, with zero scheduling effects;
owner nomination then updates the existing Work row, and the same thread,
posts, tags and labels answer under the original Work ID without being copied
or reattached. The TUI index and detail put the compact ID first from PARKED
through nomination and under the archive filter, on wide and on 60-column
terminals, and Job/attempt identifiers stay secondary.

WHAT IS REAL. Real Authority, Job and Control stores through the installed
instance fixture, the real CLI entered as argv, the real shared snapshot
through `read_status`, and the real TUI `frame`. No live provider, engine,
network or model; everything disposable lives under the test root.
"""

import contextlib
import io
import json
import uuid
from pathlib import Path

from baton_v12.authority import Authority, Refusal
from baton_v12.job_manager import submission, work_views
from tools import job_tui, work_command
from tests.tools import test_connected_creation, test_job_tui, test_parked_work_nomination

NOW = "2026-12-06T12:00:00.000Z"


class StableWorkIdCase(test_connected_creation.ConnectedCreationCase):
    capture_pair = test_parked_work_nomination.NominationCase.capture_pair
    start_argv = test_parked_work_nomination.NominationCase.start_argv
    start = test_parked_work_nomination.NominationCase.start

    def setUp(self):
        super().setUp()
        self.installed(jobs=[], line_declared_base="a" * 40, canonical_target_id="target-1")
        self.capture_pair()
        self.compact = self.captures[1]["display_id"]

    def command(self, argv, expected=0):
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            code = work_command.main(argv)
        self.assertEqual(code, expected, errors.getvalue())
        return json.loads(output.getvalue()) if expected == 0 else errors.getvalue()

    def admin(self, argv):
        """01L S6a: `admin upgrade-display-ids` (formerly a `work` verb)."""
        from tools import work_annotations
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = work_annotations.main(argv, verb="upgrade-display-ids", prog="baton-v12-stack admin upgrade-display-ids")
        self.assertEqual(code, 0)
        return json.loads(output.getvalue())

    def annotate(self, verb, *extra, work=None, expected=0):
        return self.command([verb, "--instance", self.selector,
                             "--work", work or self.compact, *extra],
                            expected=expected)

    def assert_rendered_labels(self, block, labels, view, columns):
        """05N: the row's LABELS cell, read off the rendered row at the
        layout's column, says exactly `labels` (the Authority's): all of them
        in stored order, or a whole-label prefix and "+N" counting every
        other one; only a lone label may be cut, ending in "…"."""
        _, prefix, name, _, _, width = job_tui._list_layout(view, columns)
        self.assertGreater(width, 0, 'the view has labels, so the index has a LABELS cell')
        at = 2 + prefix + 1 + name + 2
        shown = block[0][at:at + width].strip()
        if not labels:
            self.assertEqual(shown, '', block)
            return
        words = shown.split(' ')
        hidden = int(words[-1][1:]) if words[-1][:1] == '+' and words[-1][1:].isdigit() else 0
        whole = words[:-1] if hidden else words
        if len(labels) == 1 and shown != labels[0]:
            self.assertTrue(shown.endswith('…') and len(shown) > 1 and labels[0].startswith(shown[:-1]), (labels, block))
            return
        self.assertEqual(whole, labels[:len(whole)], (labels, block))
        self.assertEqual(len(whole) + hidden, len(labels), (labels, block))

    def snapshot_document(self):
        from baton_v12.job_manager.reading import read_status
        return read_status(self.owned["job_store"], authority_uuid=self.owned["authority_uuid"],
                           incarnation="observer", clock=lambda: NOW,
                           authority_store=self.owned["authority_store"])

    def discussion_rows(self):
        held = self.annotate("discussion")
        return [(one["thread"], one["seq"], one["body"], one["author"])
                for one in held["posts"]], [one["thread"] for one in held["threads"]]


class CapturedAnnotationsSurviveNomination(StableWorkIdCase):
    def test_annotations_by_compact_id_then_nomination_keeps_them_uncopied(self):
        receipt = self.captures[1]
        self.assertEqual(receipt["display_id"], self.compact)
        self.assertRegex(self.compact, r"\A[A-Z0-9]{3}\Z")
        store, _ = self.rows()
        self.assertEqual(submission.job_rows(store), [])

        # The Work is discussed, tagged and labelled BY ITS COMPACT ID while
        # parked, before any Job exists.
        opened = self.annotate("open-thread", "--thread", "main",
                               "--request-id", str(uuid.uuid4()))
        self.assertEqual(opened["work_id"], receipt["work_id"])
        for body in ("scope question", "owner note"):
            self.annotate("post", "--thread", "main", "--body", body,
                          "--request-id", str(uuid.uuid4()))
        tagged = self.annotate("tag-work", "--tag", "release=2026.12",
                               "--request-id", str(uuid.uuid4()))
        self.assertEqual(tagged["display_id"], self.compact)
        with Authority.open(self.owned["authority_store"]) as authority:
            authority.grant_capability("baton.slaw", "manage-work-labels")
        labelled = self.command(["label-work",
                                 "--authority-store", self.owned["authority_store"],
                                 "--authority-uuid", self.owned["authority_uuid"],
                                 "--participant", "baton.slaw", "--work", self.compact,
                                 "--request-id", "op-roadmap", "--label", "roadmap"])
        self.assertEqual(labelled["work_id"], receipt["work_id"])
        before_posts, before_threads = self.discussion_rows()
        self.assertEqual(len(before_posts), 2)
        self.assertEqual(before_threads, ["main"])

        # None of that scheduled anything: still parked, zero Jobs, zero
        # submissions, no selection.
        self.assertEqual(submission.job_rows(store), [])
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            self.assertEqual(authority.project_work(receipt["work_id"])["phase"], "parked")
            self.assertIsNone(authority.work_selection(receipt["work_id"]))

        # `work show` answers by the compact ID and leads with it.
        shown = self.command(["show", "--instance", self.selector,
                              "--work", self.compact])
        self.assertEqual(shown["display_id"], self.compact)
        self.assertEqual(shown["work_id"], receipt["work_id"])
        self.assertEqual(shown["admission"], "not-selected")
        self.assertEqual([one["body"] for one in shown["discussion"]["posts"]],
                         ["scope question", "owner note"])
        self.assertEqual(shown["tags"], [{"key": "release", "value": "2026.12",
                                          "at": shown["tags"][0]["at"]}])

        # Prerequisites accept the compact spelling and retain canonical IDs.
        from tools import prerequisite_command
        output = io.StringIO()
        prerequisite_command.main(["prerequisite", "add", "--instance", self.selector,
                                   "--work", self.captures[0]["display_id"],
                                   "--requires", self.compact,
                                   "--request-id", str(uuid.uuid4())], stream=output)
        edge = json.loads(output.getvalue())
        self.assertEqual(edge["work_id"], self.captures[0]["work_id"])
        self.assertEqual(edge["requires"], receipt["work_id"])

        # NOMINATION BY THE COMPACT ID updates the existing Work row; the Job
        # UUID stays a secondary execution reference.
        answered = self.start(work=self.compact)
        self.assertEqual(answered["work_id"], receipt["work_id"])
        exact = self.start()
        self.assertEqual(answered, exact)
        with Authority.open_readonly(self.owned["authority_store"]) as authority:
            projected = authority.project_work(receipt["work_id"])
            self.assertEqual(projected["phase"], "queued")
            self.assertEqual(projected["display_id"], self.compact)
            self.assertEqual(authority.resolve_work(self.compact), receipt["work_id"])
            self.assertEqual(authority.work_capture(receipt["work_id"]), receipt)
            held = authority.work_selection(receipt["work_id"])
            self.assertEqual(held["selection"]["job_id"], self.job)

        # The SAME rows answer under the original Work ID: same threads, same
        # post sequence numbers, same tags and labels -- nothing was copied,
        # reattached or renamed by nomination.
        after_posts, after_threads = self.discussion_rows()
        self.assertEqual((after_posts, after_threads), (before_posts, before_threads))
        self.assertEqual(self.annotate("tags")["tags"][0]["value"], "2026.12")
        read_back = self.command(["labels",
                                  "--authority-store", self.owned["authority_store"],
                                  "--authority-uuid", self.owned["authority_uuid"],
                                  "--work", self.compact])
        self.assertIn("roadmap", read_back["labels"])
        self.assertEqual(read_back["display_id"], self.compact)
        posted = self.annotate("post", "--thread", "main", "--body", "post-nomination",
                               "--request-id", str(uuid.uuid4()))
        self.assertEqual(posted["seq"], 3)

    def test_restart_replay_and_unknown_compact_references(self):
        receipt = self.captures[1]
        # A fresh handle with empty process memory replays the exact capture,
        # compact ID included, byte for byte.
        with Authority.open(self.owned["authority_store"]) as authority:
            replayed = authority.capture_work(
                self.owner, project_uuid=self.creation_project, source=self.source,
                display_name="B", objective="Implement objective B", labels=["backlog"],
                operation_id=receipt["operation_id"])
            self.assertEqual(json.dumps(replayed, sort_keys=True),
                             json.dumps(receipt, sort_keys=True))
            # Shared canonical decimal prefixes get distinct fixed-width IDs;
            # the existing reference remains unchanged.
            decimal = receipt["work_id"].split("-W", 1)[1]
            shared = uuid.UUID(int=int((decimal[:6] + "5" * 38)[:38]), version=4)
            added = authority.capture_work(
                self.owner, project_uuid=self.creation_project, source=self.source,
                display_name="Colliding", objective="Collides on purpose",
                labels=[], operation_id=str(shared))
            self.assertNotEqual(added["display_id"], receipt["display_id"])
            self.assertEqual(len(added["display_id"]), 3)
            self.assertEqual(authority.work_display_id(receipt["work_id"]),
                             receipt["display_id"])
        said = self.annotate("tags", work="W99999999999", expected=2)
        self.assertIn("no Job carries the compact Job ID", said)
        missing = self.start_argv(work="W99999999999")
        from baton_v12.contracts import ContractRefusal
        from tools import job_manager
        with self.assertRaisesRegex((Refusal, ContractRefusal), "no Job carries"):
            job_manager.main(missing)


class TheCompactIdLeadsEveryPresentation(StableWorkIdCase):
    def read(self, fed):
        session = job_tui.Session(fed)
        test_job_tui.read(session)
        return session

    def assert_detail_header(self, session, title):
        # Resize the same selection; the ID must survive truncation of a long
        # title and remain beside it, rather than only appearing in the body.
        selected = session.state.job_id
        for columns in (60, 80, 200):
            with self.subTest(archive=session.state.archive, columns=columns):
                index = session.frame(8, columns)
                self.assertTrue(index.lines[index.selected].startswith("> " + self.compact + " "), index.lines)
                session.key("open")
                detail = session.frame(8, columns)
                named = detail.lines[job_tui.HEADER_ROWS - 1].lstrip()   # 09Q: the page's words are header row 2
                self.assertTrue(named.startswith(self.compact + " " + title[:4]), detail.lines[:2])
                self.assertEqual(named[:3], index.lines[index.selected][2:5])
                self.assertTrue(named.endswith("…"), detail.lines[:2])
                self.assertLessEqual(max(map(len, detail.lines)), columns)
                self.assertEqual(session.state.job_id, selected)
                session.key("back")

    def test_index_detail_narrow_terminal_nomination_and_archive(self):
        title = "Work detail title " * 16
        with Authority.open(self.owned["authority_store"]) as authority:
            self.captures[1] = authority.capture_work(
                self.owner, project_uuid=self.creation_project, source=self.source,
                display_name=title, objective="Verify the detail header", labels=[],
                operation_id=str(uuid.uuid4()))
        self.compact = self.captures[1]["display_id"]
        doc = self.snapshot_document()
        row = next(work for work in doc["works"]
                   if work["work_id"] == self.captures[1]["work_id"])
        self.assertEqual(row["display_id"], self.compact)
        fed = test_job_tui.Fed(doc)
        session = self.read(fed)
        target = (self.owned["authority_uuid"], self.captures[1]["work_id"])
        while session.state.job_id != target:
            session.key("down")
        self.assert_detail_header(session, title)
        session.key("open")
        self.assertIn("Job ID: " + self.compact, "\n".join(session.frame(24, 200).lines))
        session.key("back")

        # Real nomination keeps the existing Work reference when opening its
        # Job. The long stored title forces truncation even at 200 columns.
        self.start(task=title)
        fed.next = self.snapshot_document()
        test_job_tui.read(session)
        self.assertEqual(session.state.job_id, self.job)
        self.assert_detail_header(session, title)

        # Archive is a snapshot fixture here; real archive persistence and
        # upgrade/restart are covered by ThreeCharacterLegacyIndex below.
        # 03H: a Job (Work) and its Runs are archived together.
        archived = dict(fed.next, jobs=[dict(job, archived=True)
                                       for job in fed.next["jobs"]],
                        works=[dict(work, archived=work["work_id"] == self.captures[1]["work_id"])
                               for work in fed.next["works"]])
        from tools import job_viewer
        for mode in ("archived", "all"):
            selected = __import__("baton_v12.job_manager.job_archive", fromlist=["select"]).select(archived, mode)
            self.assertEqual(len(selected["jobs"]), 1)
            archived_session = job_tui.Session(test_job_tui.Fed(archived), archive=mode)
            test_job_tui.read(archived_session)
            while archived_session.state.job_id != self.job:
                archived_session.key("down")
            self.assert_detail_header(archived_session, title)
        snapshot = job_viewer.read_snapshot(dict(archived, archive_filter="all"), received_at=1000.0)
        lines = job_viewer.render_list(snapshot, now=1000.0)
        # S5: backlog rows are Jobs too ("JOB "), so find this Job's own row.
        said = next((one for one in lines if one.startswith("JOB " + self.compact + " ")), "\n".join(lines))
        self.assertTrue(said.startswith("JOB " + self.compact + " "), said)
        self.assertIn("ARCHIVED", said)
        detail = "\n".join(job_viewer.render_detail(snapshot, self.job, now=1000.0))
        self.assertIn("Job ID       " + self.compact, detail)
        self.assertIn("Run UUID     " + self.job, detail)

    def test_filters_duplicates_and_an_earlier_producers_snapshot(self):
        doc = self.snapshot_document()
        # Project filtering keeps the Works and their IDs.
        from baton_v12.job_manager import project_views
        filtered = project_views.select(doc, self.creation_project)
        self.assertEqual({work["display_id"] for work in filtered["works"]},
                         {one["display_id"] for one in self.captures})
        # Duplicate display names stay distinguishable by the leading ID.
        displays = [work["display_id"] for work in doc["works"]]
        self.assertEqual(len(displays), len(set(displays)))
        # A snapshot an earlier producer published carries no display member:
        # the rows render with the old blank prefix and an honest detail line.
        legacy = dict(doc, works=[{key: value for key, value in work.items()
                                   if key != "display_id"} for work in doc["works"]])
        work_views.validate(legacy)
        fed = test_job_tui.Fed(legacy)
        session = self.read(fed)
        target = (self.owned["authority_uuid"], self.captures[1]["work_id"])
        while session.state.job_id != target:
            session.key("down")
        painted = session.frame(24, 160)
        self.assertTrue(painted.lines[painted.selected].startswith("> " + "".ljust(3) + " " + self.captures[1]["display_name"]))
        session.key("open")
        self.assertIn("Job ID: none (written by an earlier producer)",
                      "\n".join(session.frame(24, 200).lines))


class ThreeCharacterLegacyIndex(StableWorkIdCase):
    """Pre-734 schema and mixed issued references; real stores and publisher.

    Only the installer's frozen-runtime identity and provider/engine boundaries
    use the existing deterministic installed fixture. No live instance is used.
    """
    def setUp(self):
        from unittest import mock
        from baton_v12.authority import store as authority_store, display
        from tests.tools import test_parked_work_nomination as nomination
        from baton_v12.authority.schema import RUN_HISTORY_SCHEMA
        # Remove only the display-era extensions; S1 history is still required
        # by this build's nomination writer. This fixture models missing IDs,
        # not a historical Authority-format conversion.
        old_schema = authority_store.SCHEMA.split('CREATE TABLE IF NOT EXISTS work_display')[0] + RUN_HISTORY_SCHEMA
        fixed = iter(uuid.UUID(value) for value in (
            '10000000-0000-4000-8000-000000000001',
            '10000000-0000-4000-8000-000000000002',
            '20000000-0000-4000-8000-000000000001'))
        with mock.patch.object(authority_store, 'SCHEMA', old_schema), mock.patch.object(nomination, 'uuid4', lambda: next(fixed)):
            super().setUp()
            # The same pre-734 store already holds a nominated, archived Job.
            self.start()
            self.owner_command('take-manual-control', operation='legacy-manual')
            self.owner_command('close-job', operation='legacy-close', comment='Historical reason retained')
            # 03H: the retired Run-level verb's receipt, honoured read-only by migration.
            from tests.tools.test_terminal_job_archive import legacy_archive
            store, _ = self.rows()
            legacy_archive(store, self.job, 'legacy-archive')
            store.close()
        self.archived_job = self.job
        # A prior compact-ID producer added its table and issued these aliases.
        # Include a previously issued three-character ID and overlapping longer
        # aliases. No historical receipt is rewritten during the upgrade.
        old_compact_schema = authority_store.SCHEMA.split('CREATE TABLE IF NOT EXISTS work_short_id')[0] + RUN_HISTORY_SCHEMA
        aliases = iter(('000', 'W12', 'W1234', 'W12345'))
        def legacy_assign(core, work_id, at, wanted=None):
            # `display.assign`'s signature (06C: `wanted`, for `job load`); a capture never asks for one.
            self.assertIsNone(wanted)
            alias = next(aliases)
            core._store.run('INSERT INTO work_display VALUES (?, ?, ?)', work_id, alias, at)
            return alias
        with mock.patch.object(authority_store, 'SCHEMA', old_compact_schema), mock.patch.object(display, 'assign', legacy_assign):
            with Authority.open(self.owned['authority_store']) as authority:
                for index, title in enumerate(('Exact title', 'Exact title', 'Work title', 'Legacy tail'), 3):
                    self.captures.append(authority.capture_work(self.owner, project_uuid=self.creation_project,
                        source=self.source, display_name=title, objective='Full objective for ' + title,
                        labels=['backlog'], operation_id=f'10000000-0000-4000-8000-{index:012d}'))
                authority.add_prerequisite(self.owner, work_id=self.captures[4]['work_id'],
                    requires=self.captures[5]['work_id'], operation_id='30000000-0000-4000-8000-000000000001')
        self.before = self.snapshot_document()

    def owner_archive(self, work_id):
        from tools import disposition_command, job_manager
        closing = ['close', '--authority-store', self.owned['authority_store'], '--authority-uuid', self.owned['authority_uuid'],
                   '--participant', 'baton.slaw', '--work', work_id, '--request-id', 'legacy-job-close',
                   '--outcome', 'cancelled', '--rationale', 'Historical Job archived by its owner']
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(disposition_command.main(closing), 0, said.getvalue())
        out = io.StringIO()
        argv = ['archive-work', '--instance', self.selector, '--job', work_id, '--request-id', 'legacy-job-archive']
        self.assertEqual(job_manager.main(argv, stream=out), 0, out.getvalue())
        return json.loads(out.getvalue())

    def owner_command(self, verb, **options):
        from tools import job_manager
        argv = [verb, '--instance', self.selector, '--job', self.job]
        for key, value in options.items():
            argv.extend(['--request-id' if key in ('operation', 'operation_id', 'request') else '--' + key.replace('_', '-'), value])
        out = io.StringIO()
        self.assertEqual(job_manager.main(argv, stream=out), 0, out.getvalue())
        return json.loads(out.getvalue())

    def published_session(self, document):
        import subprocess
        from tools import stack
        settings = {'BATON_V12_JOB_STORE': self.owned['job_store'],
                    'BATON_V12_CONTROL_STORE': self.owned['control_store'],
                    'BATON_V12_AUTHORITY_UUID': self.owned['authority_uuid']}
        # Transport boundary only: publisher consumes the real store projection.
        def manager_status(argv, **kwargs):
            self.assertIn('status', argv)
            return subprocess.CompletedProcess(argv, 0, json.dumps(document), '')
        self.assertTrue(stack.publish_once(self.root, settings, runner=manager_status))
        session = job_tui.Session(job_tui.source_from(stack.snapshot_path(self.root)))  # 046: merges the archive beside it
        self.addCleanup(session.close)
        test_job_tui.read(session)
        session.key('archive-filter')
        session.key('archive-filter')
        return session

    def test_upgrade_replay_restart_nomination_archive_and_subsequent_capture(self):
        import os
        import subprocess
        import sys
        old_receipts = json.loads(json.dumps(self.captures))
        # Read-only publication left the old store unmigrated.
        self.assertIsNone(self.before['works'][0]['display_id'])
        upgraded = self.admin(['--instance', self.selector])
        self.assertEqual(self.admin(['--instance', self.selector]), upgraded)
        with Authority.open(self.owned['authority_store']) as authority:
            assigned = {one['work_id']: authority.work_display_id(one['work_id']) for one in self.captures}
            self.assertEqual(len(set(assigned.values())), len(assigned))
            self.assertTrue(all(len(value) == 3 for value in assigned.values()))
            self.assertEqual(assigned[self.captures[2]['work_id']], '000')
            self.assertEqual(assigned[self.captures[3]['work_id']], 'W12')
            for old in old_receipts:
                if old['display_id']:
                    self.assertEqual(authority.resolve_work(old['display_id']), old['work_id'])
                self.assertEqual(authority.resolve_work(assigned[old['work_id']]), old['work_id'])
                self.assertEqual(authority.resolve_work(old['work_id']), old['work_id'])
                replay = authority.capture_work(self.owner, project_uuid=self.creation_project,
                    source=self.source, display_name=old['display_name'], objective=old['objective'],
                    labels=['backlog'], operation_id=old['operation_id'])
                self.assertEqual(replay, old)
        # Restart in another interpreter, not only another handle.
        code = 'from baton_v12.authority import Authority; import json,sys\nwith Authority.open(sys.argv[1]) as a: print(json.dumps({w:a.work_display_id(w) for w in json.loads(sys.argv[2])}))'
        replayed = subprocess.run([sys.executable, '-c', code, self.owned['authority_store'], json.dumps(list(assigned))],
                                  check=True, text=True, capture_output=True)
        self.assertEqual(json.loads(replayed.stdout), assigned)
        # 01L S7 (02H), OBS-J2: the legacy Run receipt above is history only
        # and no longer hides its Job, so the owner closes the Job and archives
        # it with the Job-level act; the archived-Job assertions below hold.
        self.owner_archive(self.captures[1]['work_id'])
        after = self.snapshot_document()
        # Exercise the publisher command/dispatcher too, against these stores.
        # Only runtime observation is simulated: there are no admitted attempts.
        from tools import stack, bootstrap
        settings = {'BATON_V12_JOB_STORE': self.owned['job_store'],
                    'BATON_V12_CONTROL_STORE': self.owned['control_store'],
                    'BATON_V12_AUTHORITY_UUID': self.owned['authority_uuid'],
                    'BATON_V12_STAGE_EXECUTION_CONFIG': bootstrap.layout(self.state)['configuration']}
        from types import SimpleNamespace
        from unittest import mock
        from tools import stack_command
        def manager_command(argv, **kwargs):
            out, errors = io.StringIO(), io.StringIO()
            observer = SimpleNamespace(observe_exchange=lambda stage: None, observe_integration=lambda stage: None)
            with mock.patch('tools.stage_execution.observing_factory', return_value=observer), contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
                code = stack_command.main(argv[argv.index('manager'):])
            return subprocess.CompletedProcess(argv, code, out.getvalue(), errors.getvalue())
        self.assertTrue(stack.publish_once(self.root, settings, runner=manager_command))
        actual = stack.snapshot(self.root, now=0)['document']  # 046: the live document plus the archive beside it
        self.assertEqual({work['work_id']: work['display_id'] for work in actual['works']}, assigned)
        live_reader = job_tui.Session(job_tui.source_from(stack.snapshot_path(self.root)))
        self.addCleanup(live_reader.close)
        test_job_tui.read(live_reader)
        self.assertEqual(len(live_reader.view.jobs), len(self.captures) - 1)
        session = self.published_session(after)
        frames = []
        for columns in (60, 80, 200):
            painted = session.frame(30, columns)
            blocks, _, _ = job_tui._list_blocks(session.state, session.view, columns)
            self.assertEqual(len(blocks), len(self.captures))
            # The fixture's labels, read from the Authority itself and not
            # through the TUI's own `_row_labels`: every row, the nominated
            # (archived) Job's included, shows exactly these, in stored order.
            with Authority.open_readonly(self.owned['authority_store']) as authority:
                expected = [list(authority.labels_of(seen.get('work_id') or record.get('work_id'))) for _, seen, record in session.view.jobs]
            self.assertIn(['backlog'], expected)
            self.assertTrue(any(seen_id == self.archived_job for seen_id, _, _ in session.view.jobs))
            if columns < 80:
                # 05N (owner 2026-12-16; review r1): the LABELS cell is paid from
                # the title's width, so at 60 columns a row may wrap -- within
                # the terminal, its ID first, every label still shown. Title
                # identity and the exclusions hold over the joined block.
                for block, (_, seen, record), labels in zip(blocks, session.view.jobs, expected):
                    self.assertTrue(all(len(line) <= columns for line in block), block)
                    self.assertEqual(block[0][2:5], seen['work_display'])
                    joined = ' '.join(line.strip() for line in block)
                    title = seen.get('work_name') or record.get('display_name')
                    shown = block[0][6:].split('  ')[0]
                    self.assertTrue(block[0][6:].startswith(title) or (shown.endswith('…') and len(shown) > 1 and title.startswith(shown[:-1])), block)
                    self.assertNotIn('Historical reason', joined)
                    self.assertNotIn(self.archived_job, joined)
                    self.assertNotIn(record.get('work_id', self.archived_job), joined)
                    self.assert_rendered_labels(block, labels, session.view, columns)
                frames.append(f'AFTER {columns} columns\n' + '\n'.join(line for block in blocks for line in block))
                continue
            self.assertTrue(all(len(block) == 1 for block in blocks))
            lines = [block[0] for block in blocks]
            self.assertFalse([line for line in lines if ' | ' in line], lines)   # 098: no project | team cell
            for line, (_, seen, record) in zip(lines, session.view.jobs):
                self.assertEqual(line[2:5], seen['work_display'])
                title = seen.get('work_name') or record.get('display_name')
                # The title, or -- when a wider status column (the archived
                # Job's closed outcome) leaves too little room -- its elided
                # prefix ending in an ellipsis; never another Job's name.
                shown = line[6:].split('  ')[0]
                self.assertTrue(line[6:].startswith(title)
                                or (shown.endswith('…') and len(shown) > 1 and title.startswith(shown[:-1])), line)
                self.assertNotIn('Historical reason', line)
                self.assertNotIn(self.archived_job, line)
                self.assertNotIn(record.get('work_id', self.archived_job), line)
                self.assertLessEqual(len(line), columns)
            for line, labels in zip(lines, expected):
                self.assertIn('  ' + ' '.join(labels) + '  ' if labels else '', line + '  ')
            frames.append(f'AFTER {columns} columns\n' + '\n'.join(lines))
        for old in old_receipts:
            for query in (old['display_name'], old['work_id'], assigned[old['work_id']], *([old['display_id']] if old['display_id'] else [])):
                hits = job_tui.search_hits(session.view, query)
                target = self.archived_job if old == old_receipts[1] else (self.owned['authority_uuid'], old['work_id'])
                self.assertIn(target, hits)
        session.filter(self.creation_project)
        session.key('labels'); session.key('text:+backlog'); session.key('open')
        self.assertIn((self.owned['authority_uuid'], self.captures[0]['work_id']), job_tui.search_hits(session.view, assigned[self.captures[0]['work_id']]))
        session = self.published_session(after)
        # Detail by selection retains the Job UUID, canonical Work and reason.
        for _ in range(len(session.view.jobs)):
            if session.state.job_id == self.archived_job:
                break
            session.key('down')
        self.assertEqual(session.state.job_id, self.archived_job)
        session.key('open')
        # 09R: the Phases list's first row is the Job's information; the next, the first phase (its reason whole).
        session.key('home')
        detail = '\n'.join(session.frame(40, 220).lines)
        session.key('down')
        detail += '\n'.join(session.frame(40, 220).lines)
        self.assertIn(self.archived_job, detail)
        self.assertIn(self.captures[1]['work_id'], detail)
        self.assertIn('Historical reason retained', detail)
        # All identifiers and the complete reason remain reachable at minimum
        # terminal size through the normal detail scrolling keys. 094 (owner
        # 2026-12-22): a phase's identities and reasons are its diagnostics,
        # shown by `d` exactly as before; without it the phase shows its rounds.
        session.key('diagnostics')
        narrow = []
        # 09R: each row of the Phases list (the Job's information, then each phase) read whole in its pane.
        rows = 1 + len(job_tui._steps(session.view, session.view.job(session.state.job_id))[0])
        session.key('home')
        for _ in range(rows):
            session.key('open')
            for _ in range(100):
                narrow.extend(session.frame(8, 60).lines[job_tui.HEADER_ROWS:])   # 09Q: the body, beneath the two header rows
                session.key('down')
            session.key('back')
            session.key('down')
        self.assertIn(self.archived_job, '\n'.join(narrow))
        self.assertIn(self.captures[1]['work_id'], '\n'.join(narrow))
        self.assertIn('Historical reason retained', ''.join(line[6:] for line in narrow if line.startswith('      ')))
        session.key('back')
        target = (self.owned['authority_uuid'], self.captures[4]['work_id'])
        for _ in range(len(session.view.jobs)):
            if session.state.job_id == target:
                break
            session.key('down')
        self.assertEqual(session.state.job_id, target)
        session.key('open')
        work_detail = '\n'.join(session.frame(40, 220).lines)
        self.assertIn(self.captures[5]['work_id'], work_detail)
        self.assertIn('Prerequisites:', work_detail)
        session.key('back')
        # Nominate a previously parked Work BY its upgraded ID.
        self.job = '20000000-0000-4000-8000-000000000002'
        self.start(work=assigned[self.captures[0]['work_id']], request_file=str(Path(self.root, 'second.json')))
        self.owner_command('take-manual-control', operation='second-manual')
        with Authority.open(self.owned['authority_store']) as authority:
            fresh = authority.capture_work(self.owner, project_uuid=self.creation_project,
                source=self.source, display_name='Later', objective='Later', labels=[],
                operation_id='10000000-0000-4000-8000-000000000009')
            self.assertNotIn(fresh['display_id'], assigned.values())
            self.assertEqual(len(fresh['display_id']), 3)
            self.assertEqual({work: authority.work_display_id(work) for work in assigned}, assigned)
        nominated = self.published_session(self.snapshot_document())
        row = nominated.view.job(self.job)
        self.assertEqual(row[1]['work_display'], assigned[self.captures[0]['work_id']])
        self.assertIn('MANUAL', row[1]['labelled_headline'])
        for columns in (60, 80, 200):
            blocks, _, _ = job_tui._list_blocks(nominated.state, nominated.view, columns)
            self.assertEqual(len(blocks), len(self.captures) + 1)
            if columns >= 80:  # 05N: at 60 the LABELS cell may wrap a row (above)
                self.assertTrue(all(len(block) == 1 for block in blocks))
                self.assertFalse([block for block in blocks if ' | ' in block[0]], blocks)   # 098: no project | team cell
            # 05N review r3: the labels of EVERY row at EVERY tested width, the
            # nominated Run's row included, against the Authority's own
            # `labels_of` -- never through the TUI's `_row_labels`.
            with Authority.open_readonly(self.owned['authority_store']) as authority:
                expected = [list(authority.labels_of(seen.get('work_id') or record.get('work_id'))) for _, seen, record in nominated.view.jobs]
            self.assertEqual(expected[[key for key, _, _ in nominated.view.jobs].index(self.job)], ['backlog'])
            for block, (_, seen, _), labels in zip(blocks, nominated.view.jobs, expected):
                self.assertTrue(all(len(line) <= columns for line in block), block)
                self.assertEqual(block[0][2:5], seen['work_display'])
                self.assertNotIn(self.job, ' '.join(block))
                self.assert_rendered_labels(block, labels, nominated.view, columns)
        self.assertEqual(nominated.view.job(self.archived_job)[1]['work_display'], assigned[self.captures[1]['work_id']])
        # Retain optional portable fixture exports for before/after evidence.
        if os.environ.get('BATON_THREE_CHAR_FIXTURE'):
            Path(os.environ['BATON_THREE_CHAR_FIXTURE']).write_text(json.dumps(dict(before=self.before, after=after), indent=2) + '\n')
        if os.environ.get('BATON_THREE_CHAR_FRAMES'):
            before_session = self.published_session(self.before)
            before_lines = [block[0] for block in job_tui._list_blocks(before_session.state, before_session.view, 200)[0]]
            Path(os.environ['BATON_THREE_CHAR_FRAMES']).write_text('LEGACY REFERENCES (current renderer, before store upgrade)\n' + '\n'.join(before_lines) + '\n\n' + '\n\n'.join(frames) + '\n')


if __name__ == "__main__":
    import unittest
    unittest.main()
