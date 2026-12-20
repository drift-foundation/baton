"""04T: install a release's worker images from its tarball with the real frozen command.

SIMULATED ENGINE, REAL BUNDLE. The release is assembled the way `just release`
assembles it -- the built bundle labelled and given its worker-image record,
the worker-context written by the real `worker_image_context` (from synthetic
wheels for a synthetic lock, so no package index is reached) and the archive
written by `release._deterministic_tar`. The tarball is unpacked into a fresh
root and the UNPACKED `baton-v12-stack pool install-images` runs with nothing
from this checkout in its environment and `cwd=/`. The only stand-in is
`docker` on PATH: a shell script that records its argv and working directory
and writes an image ID. No Docker, network, provider or credential is used.

A missing selected bundle fails under `just test-packaging`; this module
belongs only to tools-packaged.
"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tarfile
import uuid

from tests.tools import test_packaging as packaging
from tests.tools import worker_context_fixture
from tools import release, release_label, worker_image_context, worker_image_install

ENGINE = r'''#!/bin/sh
# Simulated engine: record the call, write sha256(tag) as the image ID.
printf '%s|%s\n' "$PWD" "$*" >> "$ENGINE_CALLS"
iid= tag=
while [ $# -gt 0 ]; do
  case "$1" in --iidfile) iid=$2; shift ;; -t) tag=$2; shift ;; esac
  shift
done
[ -n "$FAIL_PROVIDER" ] && case "$tag" in *"$FAIL_PROVIDER"*) echo "simulated failure" ; exit 7 ;; esac
printf 'sha256:%s\n' "$(printf %s "$tag" | sha256sum | cut -c1-64)" > "$iid"
echo "simulated build of $tag"
'''


class ReleaseTarballInstall(packaging.Fixture):
    def setUp(self):
        super().setUp()
        stage = self.root / "stage"
        source = self.root / "source"
        worker_context_fixture.write_sources(source)
        wheels = self.root / "wheels"
        worker_context_fixture.write_wheels((source / "python/requirements.lock").read_text(), wheels)
        context = stage / release.WORKER_CONTEXT
        worker_image_context.write_context(source, context, wheels=wheels)
        identity = worker_image_context.digest(context / "CONTEXT.json")
        declared = worker_image_install.facts(context, worker_image_context.verify(context))
        # What the release's own build recorded beside its runtime (simulated digests).
        self.shipped = {"schema": worker_image_install.SCHEMA, "context_sha256": identity, "providers": {
            p: dict(reference=worker_image_install.reference(p, identity), digest="sha256:" + "e" * 64, **facts)
            for p, facts in declared.items()}}
        distro = stage / "distro"
        shutil.copytree(self.distro, distro, symlinks=True)
        (distro / worker_image_install.RECORD).write_text(json.dumps(self.shipped, indent=1, sort_keys=True) + "\n")
        release_label.write(distro, release_label.released("12.0.0-rc.99", "f" * 40))
        # 04Z: the user documentation this tree ships, as `just build` writes it.
        release.ship_docs(Path(__file__).resolve().parents[4], stage)
        self.archive = self.root / "baton-12.0.0-rc.99-linux-x86_64.tar.gz"
        release._deterministic_tar({"distro": distro, release.WORKER_CONTEXT: context,
                                    release.INSTALL: stage / release.INSTALL, release.DOCS: stage / release.DOCS},
                                   self.archive, 0)
        shutil.rmtree(stage)
        shutil.rmtree(source)
        self.unpacked = self.root / "unpacked"
        self.unpacked.mkdir()
        with tarfile.open(self.archive, "r:gz") as held:
            self.assertEqual({m.name.split("/")[0] for m in held.getmembers()}, set(release.ARCHIVED))
            held.extractall(self.unpacked, filter="data")
        # Self-contained: every shipped link resolves inside the unpacked release.
        self.assertEqual(release.check_docs(self.unpacked), [])
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "docker").write_text(ENGINE)
        os.chmod(self.bin / "docker", 0o755)
        self.calls = self.root / "engine-calls"
        self.state = self.root / "image-state"

    def install(self, *operands, fail=""):
        return subprocess.run([str(self.unpacked / "distro" / "baton-v12-stack"), "pool", "install-images", *operands],
                              capture_output=True, text=True, timeout=300, cwd="/",
                              env={"HOME": str(self.root), "PATH": str(self.bin) + ":/usr/bin:/bin",
                                   "ENGINE_CALLS": str(self.calls), "FAIL_PROVIDER": fail})

    def engine_calls(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_the_unpacked_command_builds_the_shipped_context_and_records_each_provider(self):
        request = str(uuid.uuid4())
        done = self.install("--request-id", request, "--state", str(self.state))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        record = json.loads((self.state / worker_image_install.RECORD).read_text())
        self.assertEqual(json.loads(done.stdout), record)
        context = self.unpacked / release.WORKER_CONTEXT
        identity = hashlib.sha256((context / "CONTEXT.json").read_bytes()).hexdigest()
        self.assertEqual(record["context_sha256"], identity)
        self.assertEqual(record["requests"], {request: {"context": str(context.resolve())}})
        marker = json.loads((worker_context_fixture.SOURCE / "worker/verifier-layout-marker.json").read_text())
        expected = {"claude": "2.1.351", "codex": "0.178.0"}
        self.assertEqual(sorted(record["providers"]), sorted(expected))
        for provider, entry in record["providers"].items():
            tag = "baton-v12-worker:" + provider + "-" + identity[:16]
            self.assertEqual(entry, {"reference": tag, "digest": "sha256:" + hashlib.sha256(tag.encode()).hexdigest(),
                                     "cli_build": expected[provider], "marker": marker})
            # The CLI build and marker are the ones the release recorded beside its runtime.
            shipped = self.shipped["providers"][provider]
            self.assertEqual((entry["cli_build"], entry["marker"]), (shipped["cli_build"], shipped["marker"]))
        calls = self.engine_calls()
        self.assertEqual(len(calls), 2)
        for line in calls:
            cwd, argv = line.split("|", 1)
            self.assertEqual(cwd, str(context.resolve()))
            self.assertRegex(argv, r"^build -f worker/Dockerfile\.(claude|codex) --iidfile \S+ -t baton-v12-worker:\S+ \.$")
        # The same request replays from the state without another build.
        again = self.install("--request-id", request, "--state", str(self.state))
        self.assertEqual((again.returncode, again.stdout), (0, done.stdout), again.stderr)
        self.assertEqual(len(self.engine_calls()), 2)

    def test_a_failed_build_names_the_provider_log_and_installed_rerun(self):
        request = str(uuid.uuid4())
        done = self.install("--request-id", request, "--state", str(self.state), fail="codex")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(done.stdout, "")
        said = done.stderr.strip()
        self.assertTrue(said.startswith("refused: codex worker image"), said)
        self.assertIn(str(self.state / "codex.log"), said)
        self.assertIn("rerun: baton-v12-stack pool install-images --request-id " + request, said)
        self.assertIn("simulated failure", (self.state / "codex.log").read_text())
        held = json.loads((self.state / worker_image_install.RECORD).read_text())
        self.assertEqual(sorted(held["providers"]), ["claude"])
        done = self.install("--request-id", request, "--state", str(self.state))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(self.engine_calls()), 3)

    def test_a_runtime_without_its_context_names_the_operand(self):
        shutil.rmtree(self.unpacked / release.WORKER_CONTEXT)
        done = self.install("--request-id", str(uuid.uuid4()), "--state", str(self.state))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        # 07Z: the printed template quotes its placeholder as one shell word.
        self.assertIn("--context " + shlex.quote("<release>/worker-context"), done.stderr)
        self.assertEqual(self.engine_calls(), [])
