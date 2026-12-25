"""04E deterministic source/context and injected Docker installation tests.

04T: the installer is the one owner of worker-image `docker build`, records each
provider's reference, digest, CLI build and marker, and is the installed
`pool install-images`. The engine is simulated; no Docker, network or provider.
"""
import ast
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from tests.tools import worker_context_fixture
from tools import stack_command
from tools import worker_image_context as context
from tools import worker_image_install as installer

SOURCE = Path(__file__).resolve().parents[3]


class WorkerDelivery(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        # Synthetic wheel bytes and hashes in a disposable lock; real Dockerfiles
        # and their complete COPY inventory are unchanged. No package/network call.
        worker_context_fixture.write_sources(self.source)
        self.wheels = self.root / 'wheels'
        worker_context_fixture.write_wheels((self.source / 'python/requirements.lock').read_text(), self.wheels)
        self.destination = self.root / 'context'
        self.calls = []

    def build(self):
        return context.write_context(self.source, self.destination, wheels=self.wheels)

    def runner(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        provider = 'codex' if 'codex' in argv[argv.index('-t') + 1] else 'claude'
        Path(kwargs['log']).write_text('simulated ' + provider + ' build\n')
        Path(argv[argv.index('--iidfile') + 1]).write_text('sha256:' + ('c' if provider == 'codex' else 'a') * 64)
        return subprocess.CompletedProcess(argv, 0)

    def test_real_release_dockerfiles_resolve_all_copy_sources(self):
        record = self.build()
        self.assertEqual(set(record['providers']), {'codex', 'claude'})
        self.assertEqual(context.verify(self.destination), record)
        for provider, recipe in context.worker_images(SOURCE):
            for name in context.copy_sources((SOURCE / recipe).read_text()):
                self.assertTrue((self.destination / name).exists(), (provider, name))
            generated = (self.destination / recipe).read_text()
            self.assertIn('--no-index --find-links=/opt/baton-image/wheels', generated)
            self.assertIn('COPY wheels /opt/baton-image/wheels', generated)
        for name in ['python/requirements.lock', 'python/tools/environment.py']:
            self.assertIn(name, record['files'])
            self.assertTrue(context.included(name, (SOURCE / '.dockerignore').read_text()))
        # The entire checkout can disappear before a consumer verifies/builds.
        shutil.rmtree(self.source)
        self.assertEqual(context.verify(self.destination), record)

    def test_0AD_the_installed_layout_follows_each_copy_destination(self):
        names = ["worker/a.py", "worker/b.py", "pkg/x/__init__.py", "pkg/x/__pycache__/i.pyc", "pkg/x/data.md"]
        text = ("COPY worker/a.py /opt/baton/a.py\nCOPY worker/a.py worker/b.py /opt/baton/sub/\n"
                "COPY pkg/x /opt/baton/x\nCOPY worker/b.py /opt/baton-image/b.py\n")
        self.assertEqual(context.installed_layout(names, text, "/opt/baton"), {
            "a.py": "worker/a.py", "sub/a.py": "worker/a.py", "sub/b.py": "worker/b.py",
            "x/__init__.py": "pkg/x/__init__.py", "x/data.md": "pkg/x/data.md"})
        self.assertEqual(list(context.copy_instructions("COPY --chmod=0555 a b /dest/\n")), [(["a", "b"], "/dest/")])

    def test_every_worker_dockerfile_has_resolvable_copy_sources(self):
        for dockerfile in sorted((SOURCE / 'worker').glob('Dockerfile*')):
            root = SOURCE / 'worker' if dockerfile.name in ('Dockerfile', 'Dockerfile.publication') else SOURCE
            sources = list(context.copy_sources(dockerfile.read_text()))
            self.assertTrue(sources, dockerfile.name)
            for name in sources:
                self.assertTrue((root / name).exists(), (dockerfile.name, name))
                if root == SOURCE:
                    self.assertTrue(context.included(name, (SOURCE / '.dockerignore').read_text()), (dockerfile.name, name))

    def test_identical_tree_produces_identical_bytes(self):
        self.build()
        other = self.root / 'second'
        context.write_context(self.source, other, wheels=self.wheels)
        self.assertEqual({p.relative_to(other).as_posix(): p.read_bytes() for p in other.rglob('*') if p.is_file()},
                         {p.relative_to(self.destination).as_posix(): p.read_bytes() for p in self.destination.rglob('*') if p.is_file()})

    def test_changed_missing_and_extra_files_are_named(self):
        self.build()
        target = self.destination / 'worker/baton_worker.py'
        original = target.read_bytes()
        target.write_bytes(b'changed')
        with self.assertRaisesRegex(context.ContextRefusal, 'changed.*worker/baton_worker.py'):
            context.verify(self.destination)
        target.unlink()
        with self.assertRaisesRegex(context.ContextRefusal, 'missing.*worker/baton_worker.py'):
            context.verify(self.destination)
        target.write_bytes(original)
        (self.destination / 'unexpected').write_text('extra')
        with self.assertRaisesRegex(context.ContextRefusal, 'extra.*unexpected'):
            context.verify(self.destination)

    def test_ignore_exclusion_and_missing_copy_refuse_by_name(self):
        path = self.source / 'worker/codex_agent.py'
        path.unlink()
        with self.assertRaisesRegex(context.ContextRefusal, 'missing COPY source: worker/codex_agent.py'):
            self.build()
        path.write_text('replacement')
        with (self.source / '.dockerignore').open('a') as stream:
            stream.write('\npython/requirements.lock\n')
        with self.assertRaisesRegex(context.ContextRefusal, 'excluded.*python/requirements.lock'):
            self.build()

    def test_wheels_must_match_lock(self):
        next(self.wheels.iterdir()).write_bytes(b'not the pinned bytes')
        with self.assertRaisesRegex(context.ContextRefusal, 'wheel lock mismatch'):
            self.build()
        self.assertFalse(self.destination.exists())

    def test_copy_parser_handles_json_flags_and_continuations(self):
        self.assertEqual(list(context.copy_sources('COPY --chmod=0555 a \\\n b /dest/\nCOPY ["a space", "b", "/dest/"]')), ['a', 'b', 'a space', 'b'])
        for text in ['COPY --from=base a /a', 'COPY ../secret /secret', 'COPY $PATH /x', 'ADD https://example.com /x']:
            with self.subTest(text=text), self.assertRaises(context.ContextRefusal):
                list(context.copy_sources(text))

    def test_symlinks_refuse_without_reading_target(self):
        self.build()
        path = self.destination / 'worker/baton_worker.py'
        path.unlink()
        path.symlink_to('/does-not-exist')
        with self.assertRaisesRegex(context.ContextRefusal, 'worker/baton_worker.py'):
            context.verify(self.destination)

    def test_install_records_both_images_and_replays_without_build(self):
        self.build()
        state = self.root / 'install'
        record = installer.install(self.destination, state, run=self.runner)
        self.assertEqual(record['providers']['claude']['digest'], 'sha256:' + 'a' * 64)
        self.assertEqual(record['providers']['codex']['digest'], 'sha256:' + 'c' * 64)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(json.loads((state / installer.RECORD).read_text()), record)
        self.assertEqual(installer.install(self.destination, state, run=self.runner), record)
        self.assertEqual(len(self.calls), 2)
        for argv, kwargs in self.calls:
            self.assertEqual(argv[:2], ['docker', 'build'])
            self.assertEqual(kwargs['cwd'], str(self.destination))
            self.assertEqual(kwargs['timeout'], 3600)

    def test_failed_provider_names_log_and_rerun_then_preserves_success(self):
        self.build()
        state = self.root / 'install'
        def failed(argv, **kwargs):
            self.runner(argv, **kwargs)
            return subprocess.CompletedProcess(argv, 7 if 'codex' in argv[3] else 0)
        with self.assertRaisesRegex(installer.InstallRefusal, 'codex.*codex.log.*rerun: the caller'):
            installer.install(self.destination, state, run=failed, rerun='the caller')
        record = json.loads((state / installer.RECORD).read_text())
        self.assertEqual(set(record['providers']), {'claude'})
        installer.install(self.destination, state, run=self.runner)
        self.assertEqual(len(self.calls), 3)

    def test_stale_iid_and_missing_new_iid_cannot_succeed(self):
        self.build()
        state = self.root / 'install'
        state.mkdir()
        (state / 'claude.iid').write_text('sha256:' + 'f' * 64)
        with self.assertRaisesRegex(installer.InstallRefusal, 'claude.*valid image ID'):
            installer.install(self.destination, state, run=lambda *a, **k: subprocess.CompletedProcess(a, 0))
        self.assertFalse((state / installer.RECORD).exists())

    def test_changed_context_refuses_replay_before_runner(self):
        self.build()
        state = self.root / 'install'
        installer.install(self.destination, state, run=self.runner)
        (self.destination / 'runtime.lock').write_text('tampered')
        with self.assertRaisesRegex(context.ContextRefusal, 'runtime.lock'):
            installer.install(self.destination, state, run=self.runner)
        self.assertEqual(len(self.calls), 2)

    def test_record_bound_to_context_and_state_kept_outside(self):
        self.build()
        with self.assertRaisesRegex(installer.InstallRefusal, 'outside'):
            installer.install(self.destination, self.destination / 'state', run=self.runner)
        state = self.root / 'install'
        installer.install(self.destination, state, run=self.runner)
        record = json.loads((state / installer.RECORD).read_text())
        record['context_sha256'] = '0' * 64
        (state / installer.RECORD).write_text(json.dumps(record))
        with self.assertRaisesRegex(installer.InstallRefusal, 'another context'):
            installer.install(self.destination, state, run=self.runner)
        self.assertEqual(len(self.calls), 2)

    def test_the_record_names_reference_digest_cli_build_and_marker_from_the_recipe(self):
        """04T: what `pool add-worker` (04S) reads as defaults, per provider."""
        record = self.build()
        identity = context.digest(self.destination / 'CONTEXT.json')
        installed = installer.install(self.destination, self.root / 'install', run=self.runner)
        marker = json.loads((SOURCE / 'worker/verifier-layout-marker.json').read_text())
        self.assertEqual(installed['schema'], 'baton.v12.worker-images/1')
        self.assertEqual(installed['context_sha256'], identity)
        expected = {'claude': ('a', '2.1.351'), 'codex': ('c', '0.178.0')}
        self.assertEqual(set(installed['providers']), set(record['providers']))
        for provider, entry in installed['providers'].items():
            self.assertEqual(entry, {'reference': 'baton-v12-worker:' + provider + '-' + identity[:16],
                                     'digest': 'sha256:' + expected[provider][0] * 64,
                                     'cli_build': expected[provider][1], 'marker': marker})
        self.assertEqual(installer.read(self.root / 'install' / installer.RECORD), installed)

    def test_cli_build_is_the_recipes_one_pinned_install(self):
        self.assertEqual(installer.cli_build('ARG V=1.2.3\nRUN npm install -g "@a/b@${V}" && true'), '1.2.3')
        self.assertEqual(installer.cli_build('RUN npm install -g "@openai/codex@0.174.0"'), '0.174.0')
        for text in ['RUN true', 'RUN npm install -g "@a/b@latest"', 'RUN npm install -g "@a/b@${UNSET}"',
                     'RUN npm install -g "@a/b@1.0.0"\nRUN npm install -g "@a/c@1.0.0"']:
            with self.subTest(text=text), self.assertRaises(context.ContextRefusal):
                installer.cli_build(text)

    def test_one_owner_builds_worker_images(self):
        """04T: no other release or install tool spells a `docker build`.

        `tools/worker_image.py` builds the W6633 REFERENCE test image from an
        engine operand with `--no-cache` and normalization; it is not a release
        or installed worker image and is the one documented exception.
        """
        owners = []
        for path in sorted((SOURCE / 'python' / 'tools').glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.List) and len(node.elts) > 1 and all(isinstance(e, ast.Constant) for e in node.elts[:2]) \
                        and [e.value for e in node.elts[:2]] == ['docker', 'build']:
                    owners.append(path.name)
        self.assertEqual(owners, ['worker_image_install.py'])
        self.assertNotIn('"docker"', (SOURCE / 'python/tools/release.py').read_text())
        self.assertIn('worker_image_install.install(', (SOURCE / 'python/tools/release.py').read_text())

    def invoke(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(installer, 'command', self.runner):
            code = stack_command.cli(['pool', 'install-images', *argv])
        return code, out.getvalue(), err.getvalue()

    def test_installed_command_builds_once_and_replays_by_request_id(self):
        self.build()
        state = str(self.root / 'state')
        code, out, err = self.invoke('--request-id', 'r-1', '--context', str(self.destination), '--state', state)
        self.assertEqual(code, 0, err)
        record = json.loads(out)
        said = err.splitlines()
        self.assertEqual(record['requests'], {'r-1': {'context': str(self.destination.resolve())}})
        self.assertEqual(len(self.calls), 2)
        # 07T (Drift 8): one line per provider says it was built now, and where its log shows Docker's cache use.
        resolved = Path(state).resolve()
        self.assertEqual(sorted(said), sorted(
            f"built    {provider} {record['providers'][provider]['digest']} by docker build; its log "
            f"{resolved / (provider + '.log')} shows any layer Docker took from its cache" for provider in record['providers']))
        code, again, err = self.invoke('--request-id', 'r-1', '--context', str(self.destination), '--state', state)
        self.assertEqual((code, again, len(self.calls)), (0, out, 2))
        said = err.splitlines()
        self.assertEqual(sorted(said), sorted(
            f"replayed {provider} {record['providers'][provider]['digest']} from {resolved / installer.RECORD}; "
            "nothing was built" for provider in record['providers']))
        # The same id with another context refuses before building anything.
        other = self.root / 'other-context'
        context.write_context(self.source, other, wheels=self.wheels)
        code, out, err = self.invoke('--request-id', 'r-1', '--context', str(other), '--state', state)
        self.assertNotEqual(code, 0)
        self.assertTrue(err.startswith('refused: '), err)
        self.assertEqual(len(self.calls), 2)

    def test_installed_command_without_a_context_names_the_operand(self):
        # 07Z (review r1 concern): the retry is rendered from its argv -- a spaced --state stays one word -- and is
        # labelled the template it is.
        import shlex
        state = str(self.root / 'my state')
        code, out, err = self.invoke('--request-id', 'r-2', '--state', state)
        self.assertEqual((code, out), (1, ''))
        self.assertIn('Template, not runnable as shown; first replace <release>/worker-context: `', err)
        printed = shlex.split(err.split('`')[1])
        self.assertEqual(printed[1:], ['pool', 'install-images', '--request-id', 'r-2', '--state', state,
                                       '--context', '<release>/worker-context'])
        code, out, err = self.invoke('--state', str(self.root / 'state'))
        self.assertEqual(code, 2)
        self.assertIn('--request-id', err)

    def test_a_frozen_runtime_builds_the_context_beside_it_and_only_its_own(self):
        """The default context is <release>/worker-context; another release's refuses."""
        self.build()
        release = self.root / 'release'
        (release / 'distro').mkdir(parents=True)
        shutil.copytree(self.destination, release / 'worker-context')
        identity = context.digest(release / 'worker-context/CONTEXT.json')
        own = release / 'distro' / installer.RECORD
        own.write_text(json.dumps({'schema': installer.SCHEMA, 'context_sha256': identity, 'providers': {}}))
        with mock.patch.object(stack_command, 'frozen', return_value=True), \
                mock.patch.object(stack_command, 'executable', return_value=str(release / 'distro/baton-v12-stack')):
            code, out, err = self.invoke('--request-id', 'r-3', '--state', str(self.root / 'state'))
            self.assertEqual(code, 0, err)
            self.assertTrue(all(line.startswith('built    ') for line in err.splitlines()), err)
            self.assertEqual(json.loads(out)['context_sha256'], identity)
            own.write_text(json.dumps({'schema': installer.SCHEMA, 'context_sha256': '0' * 64, 'providers': {}}))
            code, out, err = self.invoke('--request-id', 'r-4', '--state', str(self.root / 'state2'))
        self.assertEqual(code, 1)
        self.assertIn('not the one released with this runtime', err)
        self.assertEqual(len(self.calls), 2)

