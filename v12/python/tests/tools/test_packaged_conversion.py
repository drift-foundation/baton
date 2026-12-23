"""Host-only real frozen conversion; source verification checks the copied rows.
09I: on this build (Job store schema 20, 084L/DEP-3a) the frozen convert refuses at the format check.

No engine/provider is used. The frozen subprocess has no checkout environment.
A missing selected bundle fails; this module belongs only to tools-packaged.
"""
import os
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

    def test_frozen_convert_refuses_at_the_format_check_and_changes_nothing(self):
        """09I: RETIRED WITH SCHEMA 19, as 09E retired `test_job_store_conversion`'s cases. Job 084L (DESIGN SCH-1c,
        owner 2026-12-21) moved this build's Job store to schema 20 with no converter from 19; the upgrade is
        `job export` / `job load` (DEP-3a). The frozen convert -> verify -> cutover -> show of a schema-18 store pinned
        the in-place 18 -> 19 behaviour; the frozen command now refuses convert at the format check, every time,
        naming the move, with nothing copied or recorded and the source intact."""
        stamp = build_stamp.read(self.distro / "_internal" / build_stamp.FILENAME)
        expected = build_stamp.converter_sha256(source._DISTRIBUTION)
        self.assertEqual(stamp["job_store_converter_sha256"], expected, "host gate requires a fresh build of this candidate")
        self.assertFalse((self.distro / "_internal" / "tools" / "job_store_conversion.py").exists())
        for _ in range(2):
            done = self.ran("convert")
            self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
            for text in ("wrong converter for this build", "by export, fresh install and load", "Nothing was changed",
                         "job export", "job load"):
                self.assertIn(text, done.stdout + done.stderr)
            self.assertSourceIntact()
            for key in ("partial", "converted", "record"):
                self.assertFalse(os.path.lexists(self.names[key]))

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
