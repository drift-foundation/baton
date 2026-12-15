"""Host-only real frozen conversion; source verification checks the copied rows.

No engine/provider is used. The frozen subprocess has no checkout environment.
A missing selected bundle fails; this module belongs only to tools-packaged.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess

from tests.tools import test_job_store_conversion as source
from tests.tools import test_packaging as packaging
from tools import build_stamp, stack_command


class FrozenConversion(source.Fixture):
    def setUp(self):
        super().setUp()
        distro = packaging.built()
        self.assertIsNotNone(distro, "build a fresh runtime on the host and set BATON_V12_STACK_DISTRO")
        self.distro = self.root / "frozen"
        shutil.copytree(distro, self.distro, symlinks=True)
        self.command = self.distro / stack_command.COMMAND

    def ran(self, step):
        return subprocess.run([str(self.command), "admin", "run-store", "--instance", self.places["instance"], step]
                              + (["--settled-status", self.settled] if step == "convert" else []),
                              cwd="/", env={"HOME": str(self.root), "PATH": "/usr/bin:/bin"},
                              text=True, capture_output=True, timeout=120)

    def test_frozen_convert_records_exact_identity_and_replays(self):
        stamp = build_stamp.read(self.distro / "_internal" / build_stamp.FILENAME)
        expected = build_stamp.converter_sha256(source._DISTRIBUTION)
        self.assertEqual(stamp["job_store_converter_sha256"], expected, "host gate requires a fresh build of this candidate")
        self.assertFalse((self.distro / "_internal" / "tools" / "job_store_conversion.py").exists())
        for _ in range(2):
            done = self.ran("convert")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertSourceIntact()
            record = json.loads(Path(self.names["record"]).read_text())
            self.assertEqual(record["converter"]["sha256"], expected)
        # The fixture supplies its isolated status reader; verification still
        # exercises the real converter, store, rows, receipts and access checks.
        self.assertEqual(self.run_step("verify")[0], 0)
        for step in ("cutover", "cutover", "show"):
            done = self.ran(step)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(Path(self.names["retired"]).read_bytes(), self.source)
        history = json.loads((Path(self.destination) / source.conversion.HISTORY).read_text())
        self.assertEqual(history["converter"]["sha256"], expected)

    def test_frozen_missing_identity_refuses_before_copying(self):
        stamp_path = self.distro / "_internal" / build_stamp.FILENAME
        stamp = build_stamp.read(stamp_path)
        stamp.pop("job_store_converter_sha256", None)
        build_stamp.write(stamp_path, stamp)
        done = self.ran("convert")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("no valid converter source identity", done.stdout + done.stderr)
        self.assertSourceIntact()
        for key in ("partial", "converted", "record"):
            self.assertFalse(os.path.lexists(self.names[key]))
