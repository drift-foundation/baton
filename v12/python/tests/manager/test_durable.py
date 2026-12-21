"""08E (07O D1): `baton_v12.durable`, the one durable file replacement."""

import os
import stat
import tempfile
import unittest
from unittest import mock

from baton_v12 import durable


class DurableReplacement(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="durable-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        self.place = os.path.join(self.root, "record.json")

    def entries(self):
        return sorted(os.listdir(self.root))

    def test_replace_writes_every_byte_and_leaves_only_the_final_name(self):
        with open(self.place, "wb") as old:
            old.write(b"old")
        self.assertEqual(durable.replace(self.place, b"new bytes", mode=0o600), self.place)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"new bytes")
        self.assertEqual(self.entries(), ["record.json"])

    def test_a_short_write_is_retried_and_no_progress_refuses(self):
        real = os.write
        with mock.patch.object(os, "write", lambda handle, data: real(handle, bytes(data[:1]))):
            durable.replace(self.place, b"abcdef", mode=0o600)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"abcdef")
        with open(self.place, "wb") as old:
            old.write(b"kept")
        with mock.patch.object(os, "write", lambda handle, data: 0):
            with self.assertRaises(durable.NoProgress) as caught:
                durable.replace(self.place, b"abcdef", mode=0o600)
        self.assertIsInstance(caught.exception, OSError)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"kept", "a partial write never replaces the final name")
        self.assertEqual(self.entries(), ["record.json"], "the staging file is removed on failure")

    def test_the_file_and_its_directory_are_synced_before_return(self):
        synced = []
        real = os.fsync

        def recording(handle):
            synced.append(stat.S_ISDIR(os.fstat(handle).st_mode))
            real(handle)

        with mock.patch.object(os, "fsync", recording):
            durable.replace(self.place, b"x", mode=0o600)
        self.assertEqual(synced, [False, True], "the file, then its directory")

    def test_exact_mode_is_set_on_the_descriptor_whatever_the_umask(self):
        old = os.umask(0o077)
        try:
            durable.replace(self.place, b"x", mode=0o000, exact_mode=0o444)
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(self.place).st_mode), 0o444)

    def test_overlapping_writers_never_share_a_staging_file(self):
        """07O r1 EDGE: with one fixed staging name a second writer truncated
        the first's file and the first published it empty. Each writer stages
        its own file, so the final name holds one writer's whole bytes."""
        real = durable.write_whole
        inner = []

        def overlapping(handle, payload):
            if not inner:
                inner.append(None)
                durable.replace(self.place, b"second writer", mode=0o600)
            return real(handle, payload)

        with mock.patch.object(durable, "write_whole", overlapping):
            durable.replace(self.place, b"first writer", mode=0o600)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"first writer")
        self.assertEqual(self.entries(), ["record.json"])

    def test_a_stranded_staging_file_is_named_and_never_wedges(self):
        stranded = os.path.join(self.root, ".record.json.1.0.deadbeef" + durable.STAGING_SUFFIX)
        with open(stranded, "wb"):
            pass
        os.chmod(stranded, 0)
        durable.replace(self.place, b"x", mode=0o000, exact_mode=0o444)
        self.assertEqual([name for name in self.entries() if durable.is_staging(name)],
                         [os.path.basename(stranded)])
        self.assertFalse(durable.is_staging("record.json"))
        self.assertFalse(durable.is_staging("layout.staging"), "a dot-name only")

    def test_a_writer_callable_streams_the_payload(self):
        durable.replace(self.place, lambda stream: stream.write(b"streamed"), mode=0o600)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"streamed")

    def test_a_failing_writer_leaves_the_old_file_and_no_staging(self):
        with open(self.place, "wb") as old:
            old.write(b"old")

        def failing(stream):
            stream.write(b"half")
            raise ValueError("refused mid-write")

        with self.assertRaises(ValueError):
            durable.replace(self.place, failing, mode=0o600)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"old")
        self.assertEqual(self.entries(), ["record.json"])

    def test_names_are_relative_to_a_held_directory(self):
        held = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, held)
        durable.replace("record.json", b"held", mode=0o600, directory=held)
        with open(self.place, "rb") as reading:
            self.assertEqual(reading.read(), b"held")
        self.assertEqual(self.entries(), ["record.json"])

    def test_concurrent_default_staging_names_differ(self):
        seen = []
        real = os.open

        def recording(name, *args, **kwargs):
            seen.append(name)
            return real(name, *args, **kwargs)

        with mock.patch.object(os, "open", recording):
            durable.replace(self.place, b"1", mode=0o600)
            durable.replace(self.place, b"2", mode=0o600)
        staged = [name for name in seen if name.endswith(".staging")]
        self.assertEqual(len(set(staged)), 2, staged)


class DurableCreateAndMove(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="durable-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))

    def test_create_publishes_once_and_never_replaces(self):
        place = os.path.join(self.root, "command.json")
        durable.create(place, b"first", mode=0o000, exact_mode=0o440)
        with self.assertRaises(FileExistsError):
            durable.create(place, b"second", mode=0o600)
        with open(place, "rb") as reading:
            self.assertEqual(reading.read(), b"first")
        self.assertEqual(stat.S_IMODE(os.stat(place).st_mode), 0o440)
        self.assertEqual(os.listdir(self.root), ["command.json"], "the staging name always goes")

    def test_a_published_create_is_synced_even_when_removing_its_staging_name_fails(self):
        place = os.path.join(self.root, "command.json")
        synced = []
        real_fsync, real_unlink = os.fsync, os.unlink

        def recording(handle):
            synced.append(stat.S_ISDIR(os.fstat(handle).st_mode))
            real_fsync(handle)

        def refusing(name, *args, **kwargs):
            raise PermissionError("injected unlink failure")

        with mock.patch.object(os, "fsync", recording), mock.patch.object(os, "unlink", refusing):
            durable.create(place, b"cmd", mode=0o600)
        self.assertEqual(synced, [False, True], "the file, then the directory, despite the failed removal")
        with open(place, "rb") as reading:
            self.assertEqual(reading.read(), b"cmd")

    def test_move_renames_across_held_directories_and_syncs_both(self):
        source = os.path.join(self.root, "a")
        target = os.path.join(self.root, "b")
        os.mkdir(source)
        os.mkdir(target)
        with open(os.path.join(source, "x"), "wb") as writing:
            writing.write(b"moved")
        here, there = os.open(source, os.O_RDONLY | os.O_DIRECTORY), os.open(target, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, here)
        self.addCleanup(os.close, there)
        synced = []
        real = os.fsync

        def recording(handle):
            synced.append(handle)
            real(handle)

        with mock.patch.object(os, "fsync", recording):
            durable.move("x", "y", source_directory=here, target_directory=there)
        self.assertEqual(synced, [there, here])
        self.assertEqual((os.listdir(source), os.listdir(target)), ([], ["y"]))

    def test_make_directory_syncs_the_parent_once_and_keeps_an_existing_one(self):
        place = os.path.join(self.root, "made")
        synced = []
        real = os.fsync

        def recording(handle):
            synced.append(handle)
            real(handle)

        with mock.patch.object(os, "fsync", recording):
            self.assertTrue(durable.make_directory(place, 0o700))
            self.assertFalse(durable.make_directory(place, 0o700))
        self.assertEqual(len(synced), 1)
        path_only = os.open(self.root, os.O_PATH | os.O_DIRECTORY)
        self.addCleanup(os.close, path_only)
        self.assertTrue(durable.make_directory("below", 0o700, directory=path_only),
                        "an O_PATH holder is synced through '.'")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "below")))


if __name__ == "__main__":
    unittest.main()
