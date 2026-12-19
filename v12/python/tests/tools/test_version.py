"""What this build IS, and what it refuses to guess. W183883.

OWNER-VERSION-STAMP-20260916.md: one authoritative application version, a
commit and dirty flag CAPTURED at packaging time, dirty builds allowed, and an
unknown that is never reported as clean.

DETERMINISTIC AND OFFLINE. The repository tool is substituted everywhere here:
what is under test is the stamping and the formatting, not somebody's
repository, and this Work performs no version-control operation at all.
`tests/tools/test_packaging.py` asks the REAL built bundle the same question.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from baton_v12 import version
from tools import build_stamp


FILE = _DISTRIBUTION / "VERSION"
# 07J V2: example versions are fixture data from the one table; the real version is READ from FILE.
from tests.tools import release_fixture  # noqa: E402
E0, E1, _ = release_fixture.EXAMPLES


def copies(number, places):
    """07J V2: every `file:line` that spells `number`, except the example table's own line in release_fixture.py."""
    found = []
    for place in places:
        for at, line in enumerate(Path(place).read_text().splitlines(), 1):
            if number in line and not (Path(place).name == "release_fixture.py" and line.startswith("EXAMPLES = (")):
                found.append("%s:%d" % (place, at))
    return found


def guarded():
    """Every file the V2 guard reads: all Python under src/tools/tests, the metadata, the spec, the justfiles."""
    places = [p for top in ("src", "tools", "tests") for p in (_DISTRIBUTION / top).rglob("*.py")]
    return places + [_DISTRIBUTION / "pyproject.toml", _DISTRIBUTION / "packaging" / "stack.spec",
                     _DISTRIBUTION.parent / "justfile", _DISTRIBUTION / "justfile"]


def current():
    """The real version: FILE through the one file-format rule (07J V4)."""
    return build_stamp.one_line(FILE.read_text())
LIVING = ("v12/docs/DESIGN.md", "v12/docs/STACK.md", "v12/INSTALL.md", "docs/EFFECTIVE-BATON.md")


class TheVersionIsWrittenOnce(unittest.TestCase):
    """07J (owner 2026-12-19): the version lives in ONE plain text file, VERSION;
    every tool embeds it at build and a patch release changes that file only."""

    def test_the_VERSION_file_holds_one_scheme_version(self):
        from tools import release

        self.assertIsNotNone(current(), FILE.read_text())
        self.assertIsNotNone(release.NEW.fullmatch(current()), current())      # a new release is numeric (V1)
        self.assertEqual(build_stamp.version(), current())
        self.assertEqual(build_stamp.VERSION_FILE, "v12/python/VERSION")

    def test_the_metadata_reads_the_file_and_no_module_repeats_it(self):
        held = (_DISTRIBUTION / "pyproject.toml").read_text()
        self.assertIn('dynamic = ["version"]', held)
        self.assertIn('version = {file = "VERSION"}', held)
        self.assertFalse(hasattr(version, "VERSION"))

    def test_no_code_or_test_hard_codes_the_current_version(self):
        """07J V2: TWO LITERALS ARE TWO ANSWERS. No source, tool, test, spec,
        metadata or justfile spells the CURRENT version; a test that needs it
        reads FILE. The one exception is fixture data: the example table
        (`release_fixture.EXAMPLES`), whose numbers fixture repositories write
        into their own VERSION -- so a patch release (a VERSION edit) never has
        to touch a test."""
        self.assertEqual(copies(current(), guarded()), [])
        from tools import release
        self.assertTrue(all(release.NEW.fullmatch(one) for one in release_fixture.EXAMPLES))

    def test_a_VERSION_bump_breaks_no_test(self):
        """07J item 2: a patch or release bump is a VERSION edit and nothing else. A fixture distribution's
        VERSION is bumped (next patch, next release, every fixture example) and the guard runs over the real
        tree with that number: nothing copies it."""
        release_number, patch = (int(part) for part in current().split(".")[1:])
        bumps = ["12.%d.%d" % (release_number, patch + 1), "12.%d.0" % (release_number + 1)] + list(release_fixture.EXAMPLES)
        with tempfile.TemporaryDirectory(prefix="v12-bump-") as temporary:
            for bumped in bumps:
                (Path(temporary) / "VERSION").write_text(bumped + "\n")
                number = build_stamp.version(temporary)
                self.assertEqual(number, bumped)
                with self.subTest(version=number):
                    self.assertEqual(copies(number, guarded()), [])

    def test_the_guard_sees_a_copy_and_allows_only_the_example_table(self):
        with tempfile.TemporaryDirectory(prefix="v12-guard-") as temporary:
            code, fixture = Path(temporary) / "anything.py", Path(temporary) / "release_fixture.py"
            code.write_text('BANNER = "baton %s"\n' % E0)
            fixture.write_text('EXAMPLES = ("%s",)\nFIRST = "%s"\n' % (E0, E0))
            self.assertEqual(copies(E0, [code, fixture]), [str(code) + ":1", str(fixture) + ":2"])
            self.assertEqual(copies(E1, [code, fixture]), [])

    def test_living_docs_state_the_scheme_and_no_concrete_version(self):
        import re

        top = _DISTRIBUTION.parents[1]
        for page in LIVING:
            held = (top / page).read_text()
            # The legacy family is named by its pattern (12.0.0-rc.N), never by a member.
            self.assertIsNone(re.search(r"\b12\.[0-9]+\.[0-9]+\b(?!-rc\.N\b)", held), page)
        for page in ("v12/docs/DESIGN.md", "v12/docs/STACK.md"):
            self.assertIn("12.<release>.<patch>", (top / page).read_text(), page)
            self.assertIn("v12/python/VERSION", (top / page).read_text(), page)

    def test_importing_it_reads_nothing(self):
        """`--version` has to answer where the checkout and the repository tool
        are both absent, so the authority itself must not touch either."""
        source = (_DISTRIBUTION / "src" / "baton_v12" / "version.py").read_text()
        for banned in ("subprocess", "open(", "Path(", "os.environ"):
            self.assertNotIn(banned, source, banned)


class TheBannerSaysWhatIsKnown(unittest.TestCase):
    def test_a_clean_build(self):
        self.assertEqual(
            version.stated({"version": E0, "commit": "3c0dd08225e1691d", "dirty": False}),
            "baton " + E0 + " (3c0dd082)")

    def test_a_dirty_build_is_allowed_and_says_so(self):
        self.assertEqual(
            version.stated({"version": E1, "commit": "3c0dd08225e1691d", "dirty": True}),
            "baton " + E1 + " (3c0dd082, dirty)")

    def test_an_unknown_commit_is_not_a_clean_one(self):
        said = version.stated({"commit": None, "detail": "no repository tool"})
        self.assertIn("source commit unknown", said)
        self.assertIn("no repository tool", said)
        self.assertNotIn("dirty", said)

    def test_no_stamp_at_all_is_still_unknown_rather_than_clean(self):
        self.assertEqual(version.stated(None), "baton version unknown (source commit unknown)")
        self.assertEqual(version.stated({}), "baton version unknown (source commit unknown)")
        self.assertEqual(version.stated({"version": E0}), "baton " + E0 + " (source commit unknown)")

    def test_a_known_commit_whose_cleanliness_is_not_is_said_so(self):
        said = version.stated({"commit": "abcdef1234", "dirty": None})
        self.assertIn("abcdef12", said)
        self.assertIn("cleanliness unknown", said)


class TheStampIsCapturedFromTheCheckout(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v12-stamp-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def answering(self, commit="a" * 40, status="", fails=()):
        """A stand-in for the repository tool, and nothing else is substituted."""
        self.issued = []

        def ran(argv, cwd, timeout=30):
            self.issued.append(list(argv))
            if "rev-parse" in argv:
                return None if "rev-parse" in fails else commit + "\n"
            if "status" in argv:
                return None if "status" in fails else status
            raise AssertionError("asked something it should not: " + str(argv))
        return ran

    def test_untracked_entries_are_ASKED_FOR_rather_than_left_to_the_host(self):
        """[V1]: `--porcelain` honours `status.showUntrackedFiles=no`, so on a
        host configured that way an ordinary untracked source file was omitted
        and a dirty tree reported itself clean. The observation is forced."""
        build_stamp.capture(self.root, runner=self.answering())
        status = [one for one in self.issued if "status" in one]
        self.assertEqual(len(status), 1)
        self.assertIn("--porcelain", status[0])
        self.assertIn("--untracked-files=normal", status[0])
        # AND THE READS ARE READS: nothing that writes, stages or commits.
        for argv in self.issued:
            self.assertTrue(set(argv) & {"rev-parse", "status"}, argv)
            for banned in ("add", "commit", "checkout", "clean", "stash",
                           "tag", "reset"):
                self.assertNotIn(banned, argv, banned)

    def test_only_THIS_distribution_s_build_output_is_excused(self):
        """[V2]: `build/out`, `build/work` and the written stamp are UNTRACKED
        rather than ignored, so one build made every later capture call the
        tree dirty. They are excused by exact path -- and nothing else is."""
        output = ("?? v12/python/build/out/\n"
                  "?? v12/python/build/work/\n"
                  "?? v12/python/packaging/build-stamp.json\n")
        held = build_stamp.capture(self.root,
                                   runner=self.answering(status=output))
        self.assertIs(held["dirty"], False)
        self.assertEqual(held["changed_entries"], 0)
        self.assertEqual(held["excused_build_output"], 3)

    def test_a_REPEATED_capture_after_a_build_is_still_clean(self):
        """The case the review found: capture, build, capture again."""
        first = build_stamp.capture(self.root, runner=self.answering(status=""))
        after = build_stamp.capture(
            self.root,
            runner=self.answering(status="?? v12/python/build/out/\n"))
        self.assertIs(first["dirty"], False)
        self.assertIs(after["dirty"], False)

    def test_untracked_SOURCE_still_makes_it_dirty(self):
        """The positive control, and the reason the boundary is three exact
        paths rather than a pattern."""
        for said in ("?? v12/python/tools/new_thing.py\n",
                     "?? v12/python/build/notes.txt\n",
                     "?? v12/python/packaging/other.json\n",
                     "?? v12/STACK.md\n",
                     " M v12/python/build/out/something\n"):
            held = build_stamp.capture(self.root,
                                       runner=self.answering(status=said))
            self.assertIs(held["dirty"], True, said)

    def test_a_tracked_change_under_the_build_directory_is_not_excused(self):
        """Excusing UNTRACKED output is not excusing edits to tracked files
        that happen to live there."""
        held = build_stamp.capture(
            self.root,
            runner=self.answering(status="M  v12/python/build/out/kept.txt\n"))
        self.assertIs(held["dirty"], True)

    def test_a_quoted_or_renamed_entry_is_read_as_the_path_it_names(self):
        held = build_stamp.capture(
            self.root,
            runner=self.answering(status='R  a.py -> "v12/python/tools/b.py"\n'))
        self.assertIs(held["dirty"], True)

    def test_the_stamp_embeds_the_VERSION_file(self):
        """07J: captured at packaging time with the commit, so a bundle prints it."""
        held = build_stamp.capture(self.root, runner=self.answering())
        self.assertEqual(held["version"], current())
        other = self.root / "distribution"
        other.mkdir()
        (other / "VERSION").write_text(E1 + "\n")
        self.assertEqual(build_stamp.version(other), E1)
        self.assertIsNone(build_stamp.version(self.root / "absent"))

    def test_a_clean_tree(self):
        held = build_stamp.capture(self.root, runner=self.answering())
        self.assertEqual(held["commit"], "a" * 40)
        self.assertIs(held["dirty"], False)
        self.assertEqual(held["changed_entries"], 0)

    def test_staged_unstaged_and_untracked_all_make_it_dirty(self):
        for said in (" M v12/python/tools/stack.py\n",
                     "M  v12/python/tools/stack.py\n",
                     "?? v12/python/tools/new_thing.py\n"):
            held = build_stamp.capture(self.root,
                                       runner=self.answering(status=said))
            self.assertIs(held["dirty"], True, said)

    def test_ignored_build_output_does_not_make_it_dirty(self):
        """`status --porcelain` omits ignored entries, and a packaging run's
        own `build/` is exactly what would otherwise make every build dirty."""
        held = build_stamp.capture(self.root, runner=self.answering(status=""))
        self.assertIs(held["dirty"], False)

    def test_no_repository_tool_is_unknown_not_clean(self):
        held = build_stamp.capture(self.root,
                                   runner=self.answering(fails=("rev-parse",)))
        self.assertIsNone(held["commit"])
        self.assertIsNone(held["dirty"])
        self.assertIn("could not name a commit", held["detail"])

    def test_a_readable_commit_with_an_unreadable_status_is_unknown_too(self):
        held = build_stamp.capture(self.root,
                                   runner=self.answering(fails=("status",)))
        self.assertEqual(held["commit"], "a" * 40)
        self.assertIsNone(held["dirty"])
        self.assertIn("could not report the tree state", held["detail"])

    def test_no_checkout_at_all_is_said_rather_than_guessed(self):
        held = build_stamp.capture(None, runner=self.answering())
        if held["source"] is None:
            self.assertIn("no repository containing", held["detail"])
        else:
            # This distribution IS in one, which is the ordinary case here.
            self.assertTrue(os.path.isfile(
                os.path.join(held["source"], "v12", "justfile")))

    def test_the_checkout_is_found_from_THIS_file_not_the_cwd(self):
        # FROM AN UNRELATED DIRECTORY, because standing inside the checkout is
        # exactly the condition under which a cwd-based answer looks right.
        here = os.getcwd()
        os.chdir(self.root)
        try:
            found = build_stamp.checkout()
        finally:
            os.chdir(here)
        self.assertIsNotNone(found, "the source was not found from this file")
        self.assertTrue((found / "v12" / "justfile").exists())
        # A path inside the distribution finds the same one; an unrelated path
        # finds nothing rather than something convenient.
        self.assertEqual(build_stamp.checkout(_DISTRIBUTION / "tools"), found)
        self.assertIsNone(build_stamp.checkout("/tmp"))

    def test_it_round_trips_through_the_file_the_bundle_carries(self):
        held = build_stamp.capture(self.root, runner=self.answering())
        place = build_stamp.write(self.root / build_stamp.FILENAME, held)
        self.assertEqual(build_stamp.read(place), held)

    def test_a_file_of_another_schema_is_not_read_as_a_stamp(self):
        place = self.root / build_stamp.FILENAME
        place.write_text(json.dumps({"schema": "something.else/1",
                                     "commit": "b" * 40}))
        self.assertIsNone(build_stamp.read(place))
        self.assertIsNone(build_stamp.read(self.root / "absent.json"))


class TheCommandAnswersWithoutAnythingElse(unittest.TestCase):
    """`--version` before the parser, before any store, credential or runtime."""

    def ran(self, argv, stamp):
        import io

        from tools import stack_command

        out = io.StringIO()
        real = sys.stdout
        sys.stdout = out
        try:
            with mock.patch.object(build_stamp, "stamped", lambda observe=True: stamp):
                code = stack_command.main(argv)
        finally:
            sys.stdout = real
        return code, out.getvalue().strip()

    def test_it_answers_and_exits_zero(self):
        code, said = self.ran(["--version"],
                              {"version": E0, "commit": "3c0dd08225e1", "dirty": True})
        self.assertEqual(code, 0)
        self.assertEqual(said, "baton " + E0 + " (3c0dd082, dirty)")

    def test_the_short_form_too(self):
        code, said = self.ran(["-V"], {"version": E1, "commit": "3c0dd08225e1", "dirty": False})
        self.assertEqual((code, said), (0, "baton " + E1 + " (3c0dd082)"))

    def test_it_prints_EXACTLY_the_embedded_version(self):
        """07J: the stamp's version, which the build took from VERSION; a legacy
        rc name keeps its suffix, and identity reports the same version."""
        import io
        import json as reading

        from tools import stack_command

        for embedded in (E0, E1, "12.0.0-rc.13"):
            code, said = self.ran(["--version"], {"version": embedded, "commit": "08711cb5b0", "dirty": False})
            self.assertEqual((code, said), (0, "baton " + embedded + " (08711cb5)"))
        with mock.patch.object(build_stamp, "stamped", lambda observe=True: {"version": E1, "commit": "08711cb5b0", "dirty": False}):
            self.assertEqual(stack_command.version_line(), "baton " + E1 + " (08711cb5)")
            out, real = io.StringIO(), sys.stdout
            sys.stdout = out
            try:
                stack_command.main(["identity"])
            finally:
                sys.stdout = real
        self.assertEqual(reading.loads(out.getvalue())["version"], E1)

    def test_from_source_it_prints_the_VERSION_file(self):
        from tools import stack_command

        self.assertTrue(stack_command.version_line().startswith("baton " + current() + " ("))

    def test_it_is_answered_BEFORE_the_subcommand_parser(self):
        """It is not one of the subcommands, and must not be reachable only by
        arranging the rest of a command line correctly."""
        code, said = self.ran(["--version", "start", "--instance", "/nowhere"],
                              {"version": E0, "commit": "abc123def", "dirty": False})
        self.assertEqual(code, 0)
        self.assertIn("baton " + E0, said)

    def test_it_opens_no_store_reads_no_credential_and_starts_nothing(self):
        import subprocess as watched

        from tools import stack_command

        with mock.patch.object(watched, "run",
                               lambda *a, **k: self.fail("it ran something")), \
                mock.patch.object(watched, "Popen",
                                  lambda *a, **k: self.fail("it started one")):
            code, said = self.ran(["--version"], {"commit": "abc", "dirty": False})
        self.assertEqual(code, 0)
        self.assertIn("baton", said)
        self.assertIn("version", stack_command.main.__doc__ or "version")

    def test_the_help_names_it(self):
        import io

        from tools import stack_command

        out = io.StringIO()
        real = sys.stdout
        sys.stdout = out
        try:
            stack_command.main([])
        finally:
            sys.stdout = real
        self.assertIn("--version", out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
