"""Job 04A: `just deploy <instance> <version|staged-id>` and `just channel`, on stand-in instances.

DETERMINISTIC AND OFFLINE; NO LIVE DEPLOY. Each instance is a disposable
destination under a temporary directory with real SQLite stores carrying schema
versions. Its `status`, `stop` and `start` are answered by the injected runner
(`tests/tools/release_fixture.py`); `upgrade-runtime` runs the REAL
`runtime_upgrade.upgrade` against the unpacked runtime, with the durable status
read substituted. What is proved: the checksum is verified before anything
stops; executing work, a staged build on a release instance and a version older
than the stores are refused before anything stops, each naming its fix; the
order is stop -> upgrade-runtime -> start; and `identity` is checked against the
manifest afterwards.
"""
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

_DISTRIBUTION = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_DISTRIBUTION))
sys.path.insert(1, str(_DISTRIBUTION / "src"))
from tools import instance, release, release_label  # noqa: E402
from tests.tools import release_fixture  # noqa: E402

VERSION = release_fixture.FIRST_VERSION        # 07J: fixture data, a numeric release


class DeployFixture(release_fixture.Fixture):
    def setUp(self):
        super().setUp()
        self.released = self.release()
        self.staged = self.base / "staged" / "snapshots" / json.loads(
            (self.released / "MANIFEST.json").read_text())["staged_build"]
        self.homes = self.top / "instances"
        self.environ = {release.INSTANCES_ENV: str(self.homes)}

    def deploy(self, place, target):
        """061 rule B: an instance is named by its project and by nothing else. A fixture's instance.json stands
        for the project it was installed as, <instances root>/<project>/instance/instance.json."""
        chosen = place if type(place) is str else Path(place).parent.parent.name
        return release.deploy(chosen, target, base=self.base, stream=self.stream, run=self.run, environ=self.environ,
                              read_image=self.run.read_image)

    def just(self, *words):
        """061 (review r2, R3): a printed source recipe names this checkout's v12 justfile by absolute path.
        Round 7 (owner 2026-12-17): its words are the recipe's own, a literal or a word to fill in; no project,
        version or commit that was typed or read is put into one."""
        return " ".join(["just", "--justfile", str(_DISTRIBUTION.parent / "justfile"), *words])

    def verbs(self):
        # The verb, under its noun when the runtime serves 01L S6e spellings.
        return [next(a for a in c[1:] if not a.startswith("-") and not a.startswith("/")
                     and a not in ("instance", "scheduler"))
                for c in self.run.calls if c[0] != "git"]

    def refused(self, place, target):
        before = (place.read_bytes(), instance.manifest(place.parent / "distro")["digest"])
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, target)
        self.assertEqual((place.read_bytes(), instance.manifest(place.parent / "distro")["digest"]), before)
        self.assertNotIn("stop", self.verbs())
        return str(refused.exception)


class ADeployReplacesTheRuntime(DeployFixture):
    def test_a_release_is_verified_unpacked_and_installed_stop_upgrade_start(self):
        place = self.instance()
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # The coming runtime is asked what it serves before anything stops.
        self.assertEqual(self.verbs(), ["status", "identity", "stop", "upgrade-runtime", "start", "identity"])
        upgrade = [c for c in self.run.calls if "upgrade-runtime" in c][0]
        # Run FROM the unpacked runtime, which is then removed.
        self.assertEqual(upgrade[0], upgrade[upgrade.index("--distro") + 1] + "/" + release.COMMAND)
        self.assertFalse(os.path.exists(upgrade[0]))
        manifest = json.loads((self.released / "MANIFEST.json").read_text())
        installed = instance.read(place)
        self.assertEqual(installed["runtime"]["digest"], manifest["runtime"]["digest"])
        self.assertEqual(installed["identity"]["release"], VERSION)
        self.assertEqual(release_label.stated(release_label.read(place.parent / "distro")), VERSION)
        self.assertEqual(installed["channel"] if "channel" in installed else "dev", "dev")
        self.assertIn("deployed " + VERSION, self.stream.getvalue())
        # Job 015: upgrade-runtime took the Authority's in-place step.
        self.assertEqual(self.run.stepped, [instance.layout(str(place.parent))["authority_store"]])
        # The stores are untouched and the retired runtime is kept.
        self.assertTrue(any(p.name.startswith("distro.retired-") for p in place.parent.iterdir()))

    def test_a_staged_build_deploys_to_a_dev_instance_and_by_project_name(self):
        place = self.instance(channel="dev")
        # 061: a fresh installation is <instances root>/<project>/instance, a real directory.
        self.assertEqual(place, self.homes / "acme" / "instance" / instance.FILENAME)
        self.assertFalse((self.homes / "acme").is_symlink())
        self.assertEqual(release.deploy("acme", self.staged.name, base=self.base,
                                        stream=self.stream, run=self.run, environ=self.environ), 0)
        self.assertEqual(instance.read(place)["identity"]["release"], "staged " + self.staged.name)

    def test_a_release_instance_accepts_a_release(self):
        place = self.instance(channel="release")
        self.assertEqual(self.deploy(place, VERSION), 0)

    def test_deploying_what_already_runs_changes_nothing(self):
        place = self.instance()
        self.deploy(place, VERSION)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.assertEqual(self.verbs(), [])

    def test_rollback_is_deploying_the_older_version(self):
        place = self.instance()
        self.deploy(place, VERSION)
        self.assertEqual(self.deploy(place, self.staged.name), 0)
        self.assertEqual(instance.read(place)["identity"]["release"], "staged " + self.staged.name)


def repository(at):
    """A one-commit git repository at `at`: what `<repository>` of the installer's form is filled in with."""
    author = {"PATH": os.environ["PATH"], "HOME": str(at), "GIT_AUTHOR_NAME": "fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
              "GIT_COMMITTER_NAME": "fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid", "GIT_CONFIG_NOSYSTEM": "1"}
    Path(at).mkdir(parents=True)
    (Path(at) / "README").write_text("fixture\n")
    for argv in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "fixture project"]):
        subprocess.run(argv, cwd=str(at), env=author, check=True, capture_output=True)
    return str(at)


def filled(line, blanks):
    """`line` as an operator completes it: each <blank> that stands OUTSIDE quotes replaced by its value as one
    quoted word. A `<` outside quotes that is no blank named in `blanks` fails here: that is an operand printed
    raw, which a shell reads as a redirection (061 review r4, C-d)."""
    out, quoted, at = [], None, 0
    while at < len(line):
        one = line[at]
        if quoted:
            quoted = None if one == quoted else quoted
        elif one == "\\":
            out.append(line[at:at + 2])
            at += 2
            continue
        elif one in "'\"":
            quoted = one
        elif one == "<":
            end = line.index(">", at)
            out.append(shlex.quote(blanks[line[at + 1:end]]))
            at = end + 1
            continue
        out.append(one)
        at += 1
    return "".join(out)


class AnInstanceIsNamedByItsProject(DeployFixture):
    """061 (owner 2026-12-12, 2026-12-15, 2026-12-17): an instance is named by its project and upgraded in
    place. An installation made under a timestamp directory keeps that real path, because its records hold
    absolute paths, and is named by a <project> link beside it. The retired `current` link selects nothing."""

    def legacy(self, project="acme"):
        place = self.instance(name="20261201T000000Z")
        if project is not None:
            os.symlink("20261201T000000Z", self.homes / project)
        os.symlink("20261201T000000Z", self.homes / release.RETIRED_LINK)
        self.run.calls.clear()
        return place

    def test_a_timestamp_installation_deploys_in_place_by_its_project_link(self):
        place = self.legacy()
        before = instance.read(place)["destination"]
        self.assertEqual(release.deploy("acme", VERSION, base=self.base, stream=self.stream, run=self.run,
                                        environ=self.environ), 0)
        installed = instance.read(place)
        # In place: the real path is unchanged, nothing was moved and no directory was added.
        self.assertEqual(installed["destination"], before)
        self.assertEqual(before, str(self.homes / "20261201T000000Z" / "instance"))
        self.assertEqual(installed["identity"]["release"], VERSION)
        self.assertEqual(sorted(p.name for p in self.homes.iterdir()), ["20261201T000000Z", "acme", "current"])
        self.assertEqual(os.readlink(self.homes / "acme"), "20261201T000000Z")
        # The link is a name only: its selector reads as the same instance.
        self.assertEqual(instance.read(self.homes / "acme" / "instance" / instance.FILENAME), installed)

    def test_the_resolver_itself_refuses_what_is_not_a_project_name(self):
        """Whoever calls it: `deploy` and `set_channel` refuse a word that is not a project name with nothing
        asked of the runtime. Neither follows `current`, nor reads a path, to say which project was meant. Round 7
        (owner 2026-12-17): the word is an invalid project name, with why, and what is printed is the recipe's
        fixed form; nothing that was typed, the version and the channel included, is put back into a command."""
        place = self.legacy()
        named = " (a project name is one directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current')"
        for chosen, why in (("current", "invalid project name 'current': `current` is the retired instance link's name, which no recipe takes or follows"),
                            ("current/", "invalid project name 'current/': it is a path, and a project is named, never located"),
                            (str(self.homes / "acme" / "instance"), "/acme/instance': it is a path, and a project is named, never located"),
                            ("20261201T000000Z", "invalid project name '20261201T000000Z': a timestamp is the retired way to name an instance")):
            with self.assertRaises(release.ReleaseRefusal) as refused:
                self.deploy(chosen, VERSION)
            self.assertIn(why + named + ". Nothing was followed or changed.\n", str(refused.exception))
            self.assertEqual([line.strip() for line in str(refused.exception).splitlines() if line.startswith("    ")],
                             [self.just("deploy", "<project>", "<version|staged-id>"), self.just("releases")])
            self.assertNotIn(VERSION, str(refused.exception))
            self.assertNotIn(" deploy acme", str(refused.exception))
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.set_channel(str(self.homes / "current" / "instance"), "beta", stream=self.stream, environ=self.environ)
        self.assertIn("\n    " + self.just("channel", "<project>", "<dev|release>") + "\n", str(refused.exception))
        self.assertNotIn("beta", str(refused.exception))
        self.assertEqual(self.verbs(), [])
        self.assertNotIn("channel", json.loads(place.read_text()))

    def test_every_command_a_deploy_prints_is_the_fixed_form_and_never_the_timestamp_path(self):
        """Review r2 (R2): what a deploy prints after it has selected an installation kept under a timestamp
        directory never names its real path, a word the recipes refuse. Round 7: it names nothing that was typed
        either. It is the recipe with its words to fill in."""
        place = self.legacy()
        form = self.just("deploy", "<project>", "<version|staged-id>")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy("acme", "12.9.9")
        self.assertIn("list what exists with: " + self.just("releases"), str(refused.exception))
        (place.parent / "runtime-upgrade.json").write_text("{torn")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy("acme", VERSION)
        self.assertIn(") and rerun " + form, str(refused.exception))
        self.assertNotIn(" deploy acme", str(refused.exception))
        self.assertNotIn("deploy " + str(self.homes / "20261201T000000Z"), str(refused.exception))
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy("20261201T000000Z", VERSION)
        self.assertEqual([line.strip() for line in str(refused.exception).splitlines() if line.startswith("    ")],
                         [form, self.just("releases")])



class TheRecipesTakeAProject(DeployFixture):
    """061 rule B (owner 2026-12-17): ONE TABLE over every shape of name, THROUGH `just` ITSELF, for every recipe.

    A recipe takes a bare project name, `^[a-z0-9][a-z0-9._-]{0,62}\\Z` and not `current`, and nothing else:
    no path, no `/`, no `..`, nothing to tidy or resolve. The instance is <instances root>/<name>/instance, where
    <name> is a real directory or the legacy link whose target is exactly the name of a timestamp directory
    directly under the root that holds an installation; a link to anything else is refused.

    ROUND 7 (owner 2026-12-17: "we don't need rename feature, we can just say 'invalid name and explain why'"): a
    word that is no project name is refused in one sentence, and EVERY refusal prints the same two lines
    whatever was typed: the recipe's fixed form, with its words to fill in, and the listing. No word of the
    request is in either, nothing is renamed, linked or guessed, and the form, filled in, is RUN here from the
    filesystem root and does the verb.

    THE RECIPES ARE THE REAL ONES (review r3): the source recipes of v12/justfile, and under each stand-in
    instance the deployed justfile `bootstrap.deployed_justfile` writes, driving a stand-in command that records
    its arguments."""

    JUSTFILE = _DISTRIBUTION.parent / "justfile"
    LEGACY, UNNAMED, LINKED = "20261201T000000Z", "20261209T000000Z", "20261205T000000Z"
    ODD, DOTTED, LONG = "Odd_Name", "0.b_c-d", "a" * 63
    EVIL = "x$(touch $PWNED)y;z `touch $PWNED` 'q\""
    HOLLOW = "20261207T000000Z"
    BAD_LINKS = ("viats", "sneaky", "slashed", "absolute", "outside", "dangling", "loop-a", "hollow")
    FORMS = {"deploy": "deploy <project> <version|staged-id>", "channel": "channel <project> <dev|release>", "start": "start <project>",
             "stop": "stop <project>", "status": "status <project>", "monitor": "monitor <project>", "instance": "instance <project>",
             "bootstrap": "bootstrap <inputs.json> <project>", "releases": "releases"}
    FILLS = {"project": "other", "version|staged-id": "12.9.9", "dev|release": "release"}
    NAMED = " (a project name is one directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current')"
    RECIPES = (("deploy", "12.9.9"), ("channel", "release"), ("start",), ("stop",), ("status",), ("monitor", "7"))
    SAID = {"start": "instance start --instance {0}", "stop": "instance stop --instance {0}",
            "status": "status --instance {0}", "monitor": "monitor --instance {0} --interval 7"}
    NAMES = {"other": "other", "legacy": "acme"}

    def setUp(self):
        super().setUp()
        self.just_program = shutil.which("just")
        if self.just_program is None:
            raise AssertionError("`just` is not on PATH; this case runs the recipes themselves.")
        self.asked = self.top / "asked.log"
        self.pwned = self.top / "pwned"
        self.source = "just --justfile " + str(self.JUSTFILE)
        self.listed = set()

    def installed(self, name, homes=None):
        from tools import bootstrap
        place = self.instance(name=name, homes=homes)
        places = instance.layout(str(place.parent))
        Path(places["command"]).write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(self.asked)) + "\n")
        Path(places["justfile"]).write_text(bootstrap.deployed_justfile(places))
        instance.publish(place, dict(instance.read(place), runtime=instance.manifest(places["distro"])))
        return place

    def layout(self):
        """Every shape at once. Returns {label: the instance.json a row may reach}."""
        homes = self.homes
        places = {"legacy": self.installed(self.LEGACY), "other": self.installed("other"),
                  "dotted": self.installed(self.DOTTED), "long": self.installed(self.LONG),
                  "unnamed": self.installed(self.UNNAMED), "odd": self.installed(self.ODD),
                  "evil": self.installed(self.EVIL), "dev": self.installed("dev", homes=self.top / "elsewhere")}
        os.symlink(self.LEGACY, homes / "acme")                         # THE LEGACY LINK: exactly a timestamp directory's name
        os.symlink(self.LEGACY, homes / "current")                      # the retired link
        os.symlink(self.LEGACY, homes / self.LINKED)                    # a timestamp SYMLINK
        os.symlink(self.LINKED, homes / "viats")                        # a link to a timestamp symlink
        os.symlink(self.LEGACY + "/../other", homes / "sneaky")         # a target that only starts as a timestamp (r4 C-f)
        os.symlink(self.LEGACY + "/", homes / "slashed")                # a target that is more than the name
        os.symlink(str(homes / self.LEGACY), homes / "absolute")        # an absolute target
        os.symlink("other", homes / "alias")                            # 08D: a team name, a link to a project's directory
        os.symlink(str(self.top / "elsewhere" / "dev"), homes / "outside")      # a link out of the instances root
        os.symlink("20261231T000000Z", homes / "dangling")              # a timestamp name with no directory
        (homes / self.HOLLOW).mkdir()
        os.symlink(self.HOLLOW, homes / "hollow")                       # a timestamp directory that holds no installation (round 7)
        os.symlink("loop-b", homes / "loop-a")                          # a loop of links
        os.symlink("loop-a", homes / "loop-b")
        (homes / "broken").mkdir()
        os.symlink("../other/instance", homes / "broken" / "instance")  # <project>/instance is itself a link
        (homes / "empty").mkdir()
        (homes / "plain").write_text("")
        return places

    def table(self):
        """[(the word typed, the label of the installation it selects, or None for a word that is refused)]."""
        homes, top = self.homes, self.top
        # 08D (finding D51): a team name, the link to a project's directory beside it, selects that project's
        # instance by its real path, as the legacy link does.
        rows = [("acme", "legacy"), ("other", "other"), (self.DOTTED, "dotted"), (self.LONG, "long"), ("alias", "other")]
        # NOT A NAME: `current`, a line break, a character outside the set, a leading dot or dash, too long. And
        # a word naming nothing, or a directory that holds no instance of its own.
        rows += [(word, None) for word in (
            "current", "current\n", "other\n", "acme\n", "\nother", "Other", "OTHER", "a b", "a$b", "a;b", "é", "_other",
            "a" * 64, "$(touch $PWNED)", ".other", "-other", "--other", ".", "..", "...", "~", "*", self.LINKED,
            "20261231T000000Z", "broken", "empty", "plain", "nosuch")]
        # A PATH, any path: to a project, through one, to its instance.json, out of the root, with `..` in it.
        rows += [(str(word), None) for word in (
            "other/", "acme/", "./other", "../instances/other", "instances/other", "other/instance", "other/..", "../..",
            "/", "a/../other", homes / "other", homes / "other" / "instance", homes / "other" / "instance" / instance.FILENAME,
            homes / "acme" / "instance", "current/instance", "current/../other", homes / "current" / "instance",
            top / "elsewhere" / "dev" / "instance", "~/baton-instances/other")]
        # A REAL DIRECTORY UNDER THE ROOT THAT HOLDS AN INSTALLATION but is no project name, a timestamp directory
        # with or without a project link included: an invalid name like any other. Nothing says which project was
        # meant, and nothing renames it. Shell syntax in such a name is only ever a quoted word of the sentence.
        rows += [(word, None) for word in (self.LEGACY, self.UNNAMED, self.ODD, self.EVIL, self.HOLLOW)]
        # A LINK THAT IS NO NAME LINK is never followed, a link to an empty timestamp directory included.
        rows += [(name, None) for name in self.BAD_LINKS]
        return rows

    def shell(self, line, where="/", **environ):
        from tools import environment
        # The prepared interpreter by its own path, so a case may give the shell another HOME.
        return subprocess.run(["bash", "-c", line], capture_output=True, text=True, timeout=120, cwd=str(where),
                              env={**os.environ, "BATON_INSTANCES_ROOT": str(self.homes), "BATON_RELEASE_ROOT": str(self.base),
                                   "PWNED": str(self.pwned), environment.VENV_ENV: str(environment.venv_path()), **environ})

    def typed(self, verb, chosen, *operands):
        return shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), verb, str(chosen), *operands])

    def held(self, places):
        return ([place.read_bytes() for place in places.values()], self.asked.read_text() if self.asked.exists() else "",
                sorted((name, os.readlink(self.homes / name) if (self.homes / name).is_symlink() else "")
                       for name in os.listdir(self.homes)))

    def lines(self, done):
        return [line.strip() for line in done.stderr.splitlines() if line.startswith("    ")]

    def form(self, recipe):
        return self.source + " " + self.FORMS[recipe]

    def why(self, word, installing=False):
        """What a refusal says of `word`, decided here by the rule itself and not by the module under test."""
        if word == "current" or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,62}", word):
            reason = ("`current` is the retired instance link's name, which no recipe takes or follows" if word == "current"
                      else "a timestamp is the retired way to name an instance" if re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", word)
                      else "it is a path, and a project is named, never located" if "/" in word or word in (".", "..")
                      else "it is longer than 63 characters" if len(word) > 63
                      else "it does not start with a lowercase letter or a digit" if not re.match("[a-z0-9]", word)
                      else "it has a character other than lowercase letters, digits, `.`, `_` and `-`")
            return "invalid project name " + repr(word) + ": " + reason + self.NAMED
        if word in self.BAD_LINKS:
            return "the link " + str(self.homes / word) + " is not a project's name link, and a recipe follows no other (061, owner 2026-12-17)"
        if word == "alias" and installing:              # 08D: reads go through a team name; nothing installs there
            return str(self.homes / word) + " is a team name, the link to other, and an installation goes into its project's own directory"
        if word == "broken":
            return str(self.homes / word / "instance") + (" is a link, and nothing is installed through a link but a project's name link" if installing
                                                          else " is a link, and a recipe follows no link but a project's name link")
        if installing:
            return str(self.homes / word) + " is neither a directory nor a project's name link"
        return "there is no instance named " + repr(word) + " under " + str(self.homes)

    def ran(self, places, label, verb, line, where="/", at=None, interval="7"):
        """`line` did what `verb` does on the installation `label`, by its real path, and on no other."""
        for place in places.values():
            instance.publish(place, dict(instance.read(place), channel="dev"))
        self.asked.unlink(missing_ok=True)
        done = self.shell(line, where)
        if verb == "deploy":         # no such version: past the instance, at the target
            self.assertEqual(done.returncode, 2, (line, done.stderr))
            self.assertIn("there is no release or staged build named '12.9.9'", done.stderr, line)
        else:
            self.assertEqual(done.returncode, 0, (line, done.stderr))
        if verb == "channel":
            self.assertEqual({name: instance.read(place)["channel"] for name, place in places.items()},
                             {name: "release" if name == label else "dev" for name in places}, line)
        elif verb != "deploy":
            # What the REAL deployed justfile handed its command: the verb and this instance's own selector.
            self.assertEqual(self.asked.read_text(), self.SAID[verb].format(at or places[label]).replace("--interval 7", "--interval " + interval) + "\n", line)
        self.assertFalse(self.pwned.exists(), "a name was executed as shell source: " + line)

    def refused(self, places, verb, chosen, operands):
        before = self.held(places)
        done = self.shell(self.typed(verb, chosen, *operands), self.top)
        self.assertEqual(done.returncode, 2, (verb, chosen, done.stderr))
        self.assertIn("refused: " + self.why(chosen), done.stderr)
        self.assertIn(". Nothing was followed or changed.\n", done.stderr)
        self.assertEqual(self.held(places), before, (verb, chosen))
        self.assertFalse(self.pwned.exists(), "a refused name was executed as shell source: " + chosen)
        # THE FIXED FORM AND THE LISTING, whatever was typed: no word of the request is in either.
        self.assertEqual(self.lines(done), [self.form(verb), self.form("releases")], (verb, chosen, done.stderr))

    def test_every_shape_of_name_is_accepted_or_refused_by_every_recipe_and_the_printed_form_runs(self):
        places = self.layout()
        for verb, *operands in self.RECIPES:
            for chosen, reached in self.table():
                with self.subTest(verb=verb, chosen=chosen):
                    if reached is not None:
                        self.ran(places, reached, verb, self.typed(verb, chosen, *operands), self.top)
                    else:
                        self.refused(places, verb, chosen, operands)
            with self.subTest(form=verb):
                # THE FORM, FILLED IN, RUNS, from the filesystem root, and does the verb on the project it names.
                line = filled(self.form(verb), self.FILLS)
                self.assertEqual(subprocess.run(["bash", "-n", "-c", line]).returncode, 0, line)
                self.ran(places, "other", verb, line, interval="5")
        # No project was named at all: the same two lines. (A lifecycle recipe with no operand is the source stack's.)
        for verb, operand in (("deploy", "12.9.9"), ("channel", "release")):
            done = self.shell(self.typed(verb, "", operand), self.top)
            self.assertEqual(done.returncode, 2, done.stderr)
            self.assertIn("refused: no project was named. Nothing was changed.\n", done.stderr)
            self.assertEqual(self.lines(done), [self.form(verb), self.form("releases")])
        # THE LISTING: a project by its name, and what no project names said for what it is. A timestamp directory
        # keeps its path and is named by the one link a recipe follows, which is printed, run here, and reaches
        # it; a directory under any other name has an invalid project name, and nothing renames or moves it.
        said = self.shell(self.form("releases"))
        self.assertEqual(said.returncode, 0, said.stderr)
        self.assertIn("\n  acme (kept at " + self.LEGACY + ")  channel ", said.stdout)
        self.assertIn("\n  retired: " + str(self.homes / "current") + " is followed by no recipe", said.stdout)
        link = "ln -s -- " + self.UNNAMED + " " + str(self.homes) + "/<project>"
        self.assertIn("\n      no project names it; it keeps its path, and this link names it, replacing <project>: " + link + "\n", said.stdout)
        self.assertIn("\n      " + self.why(self.ODD) + "; no recipe selects it\n", said.stdout)
        self.assertIn("\n      " + self.why(self.EVIL) + "; no recipe selects it\n", said.stdout)
        self.assertNotIn("mv -- ", said.stdout)
        self.assertEqual(said.stdout.count("ln -s -- "), 1, said.stdout)
        self.assertNotIn(self.HOLLOW, said.stdout)
        self.assertEqual(self.shell(filled(link, {"project": "named"})).returncode, 0, link)
        self.assertEqual(os.readlink(self.homes / "named"), self.UNNAMED)
        self.ran(places, "unnamed", "status", self.typed("status", "named"), self.top)
        self.assertFalse(self.pwned.exists())

    def test_every_entry_of_the_one_table_of_forms_is_filled_in_and_run(self):
        """Round 8 (owner 2026-12-17, review r7 C-d): EVERY refusal prints its command from ONE TABLE,
        `instance_name.FORMS`, and each entry is complete enough to run once its words are filled in. THE WALK:
        every entry of the table, as `instance_name.form` prints it, filled in and run from the filesystem
        root, with what it did checked. An entry added to the table without a run here fails this test.

        What "ran" is, per entry: the lifecycle recipes and `channel` do their verb on the project through the
        real deployed justfile; `instance` prints the project's real directory; `releases` lists it; `deploy`
        of the build a project already runs is answered `unchanged`, exit 0, by the real deploy; `bootstrap`
        reaches the installer with the named inputs and project (its build is recorded, not run); and the
        installer's own command is admitted for the project under the instances root (admission is stopped
        there; tests/tools/test_packaged_release_commands.py installs with it from the real bundle)."""
        from unittest import mock
        from tools import bootstrap, instance_name
        places = self.layout()
        shipped = self.instance(name="shipped", channel="dev")                       # a project that runs the staged build
        distro = instance.layout(str(shipped.parent))["distro"]
        shutil.rmtree(distro)
        shutil.copytree(self.staged / "distro", distro, symlinks=True)
        instance.publish(shipped, dict(instance.read(shipped), runtime=instance.manifest(distro)))
        inputs = str(self.top / "inputs.json")
        fills = {"project": "other", "version|staged-id": self.staged.name, "dev|release": "release", "inputs.json": inputs,
                 "repository": repository(self.top / "project")}
        ran = set()
        for recipe, words in instance_name.FORMS.items():
            with self.subTest(form=recipe):
                label, line = instance_name.form(recipe)
                blanks = [word for word in words if isinstance(word, instance_name.Blank)]
                self.assertTrue(all(blank in label for blank in blanks) and (blanks or recipe == "releases"), label)
                self.assertTrue(all(isinstance(word, instance_name.Blank) or re.fullmatch("--[a-z-]+", word) for word in words), words)
                if recipe == instance_name.INSTALLER_COMMAND:
                    self.assertEqual(line, "baton-v12-stack " + recipe + " " + " ".join(words))
                else:
                    self.assertEqual(line, self.source + " " + self.FORMS[recipe])
                whole = filled(line, dict(fills, project="shipped") if recipe == "deploy" else dict(fills, project="fresh") if "bootstrap" in recipe else fills)
                self.assertEqual(subprocess.run(["bash", "-n", "-c", whole]).returncode, 0, whole)
                if recipe in self.SAID or recipe == "channel":
                    self.ran(places, "other", recipe, whole, interval="5")
                elif recipe == "instance":
                    before = self.held(places)
                    done = self.shell(whole)
                    self.assertEqual((done.returncode, done.stdout), (0, str(places["other"].parent) + "\n"), done.stderr)
                    self.assertEqual(self.held(places), before)
                elif recipe == "releases":
                    done = self.shell(whole)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn("\n  other  channel ", done.stdout)
                elif recipe == "deploy":
                    done = self.shell(whole)
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn("unchanged " + str(shipped.parent) + " already runs staged " + self.staged.name, done.stdout)
                elif recipe == "bootstrap":
                    done = self.shadowed(whole)
                    self.assertIn("there is no input document at " + inputs, done.stdout + done.stderr, whole)
                    self.assertIn("build", (self.top / "built.log").read_text())
                else:
                    self.assertEqual(recipe, instance_name.INSTALLER_COMMAND)
                    words, seen = shlex.split(whole), []
                    Path(inputs).write_text("{}")

                    def admit(destination, distro):
                        seen.append(destination)
                        raise bootstrap.BootstrapRefusal("stopped at the admission of " + destination)
                    with mock.patch.dict(os.environ, {"BATON_INSTANCES_ROOT": str(self.homes)}), mock.patch.object(bootstrap, "admit", admit), \
                            mock.patch.object(bootstrap, "credential_preflight"), mock.patch.object(bootstrap, "_routing_preflight"), \
                            mock.patch.object(sys, "stderr", io.StringIO()):
                        bootstrap.main(words[3:], stream=io.StringIO())
                    self.assertEqual((words[:3], seen), (["baton-v12-stack", "instance", "bootstrap"], [str(self.homes / "fresh" / "instance")]))
                    Path(inputs).unlink()
                ran.add(recipe)
        self.assertEqual(ran, set(instance_name.FORMS))
        self.assertEqual(sorted(ran), ["bootstrap", "channel", "deploy", "instance", "instance bootstrap", "monitor", "releases", "start", "status", "stop"])
        self.assertFalse((self.homes / "fresh").exists())
        self.assertFalse(self.pwned.exists())

    def test_a_project_name_is_one_shape(self):
        """Rule B: `^[a-z0-9][a-z0-9._-]{0,62}\\Z` and not `current`, the WHOLE word, so a trailing line break is
        not one (review r4). The listing names an installation by its project, and one no project names by
        the directory it is kept in."""
        from tools import instance_name
        self.assertEqual(instance_name.NAME.pattern, r"^[a-z0-9][a-z0-9._-]{0,62}\Z")
        for name in ("a", "acme", "0day", "a.b_c-d", "a" * 63):
            self.assertTrue(instance_name.project_name(name), name)
        for name in ("", "A", "Acme", "-a", ".a", "_a", "a b", "a/b", "a$b", "a;b", "é", "a" * 64, "current", "current\n",
                     "acme\n", "\nacme", "acme\r", "acme\x00", "20261201T000000Z", ".", "..", "a\nb", None, b"acme"):
            self.assertFalse(instance_name.project_name(name), name)
        odd, legacy = self.installed(self.ODD), self.installed(self.LEGACY)
        self.assertEqual(instance_name.installations(str(self.homes)), [(None, str(legacy), self.LEGACY), (None, str(odd), self.ODD)])
        os.symlink(self.LEGACY, self.homes / "acme")
        os.symlink(self.LEGACY, self.homes / "second")                  # one installation is listed once
        self.assertEqual(instance_name.installations(str(self.homes)), [(None, str(odd), self.ODD), ("acme", str(legacy), self.LEGACY)])
        self.assertEqual(instance_name.select("acme", "status", environ=self.environ),
                         instance_name.Selection(str(legacy), "acme", "acme"))
        self.assertEqual(instance_name.select("second", "status", environ=self.environ).place, str(legacy))
        for path in (self.homes / "acme" / "instance", self.homes / "acme" / "instance" / instance.FILENAME, "acme/", "./acme"):
            with self.assertRaises(instance_name.Refusal):
                instance_name.select(str(path), "status", environ=self.environ)
        listed = self.shell(self.source + " releases")
        self.assertIn("\n  acme (kept at " + self.LEGACY + ")  channel ", listed.stdout)
        self.assertIn("\n  " + self.ODD + "  channel ", listed.stdout)
        self.assertIn("\n      " + self.why(self.ODD) + "; no recipe selects it\n", listed.stdout)
        self.assertNotIn("mv -- ", listed.stdout)

    def shadowed(self, line, **environ):
        """`line` with the BUILD recorded instead of run: the two-operand bootstrap builds a runtime before it
        installs, and a test does not. The outer `just` is the real one; the one the recipe body calls is not."""
        shadow = self.top / "shadow"
        shadow.mkdir(exist_ok=True)
        (shadow / "just").write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(self.top / "built.log")) + "\n")
        (shadow / "just").chmod(0o755)
        self.assertTrue(line.startswith("just ") or " just --justfile " in line, line)
        return self.shell(line.replace("just --justfile", shlex.quote(self.just_program) + " --justfile", 1),
                          PATH=str(shadow) + os.pathsep + os.environ["PATH"], **environ)

    def test_a_real_directory_named_current_is_an_invalid_name_like_any_other(self):
        """N4: `current` is refused, a real directory too, and NO link names it: the one link a recipe follows
        is a project's legacy link to a real TIMESTAMP directory. Review r5 and r6 found the rename advice for
        such a directory wrong twice. Round 7 (owner 2026-12-17): there is none. The listing says its name is
        invalid, and every recipe refuses it, and a link to it, with the same two lines as any other word."""
        place = self.installed("current")
        places = {"current": place}
        os.symlink("current", self.homes / "viacurrent")
        said = self.shell(self.form("releases")).stdout
        self.assertIn("\n  current  channel ", said)
        self.assertIn("\n      " + self.why("current") + "; no recipe selects it\n", said)
        for absent in ("viacurrent", "mv -- ", "ln -s", "justfile status"):
            self.assertNotIn(absent, said)
        before = self.held(places)
        link = "the link " + str(self.homes / "viacurrent") + " is not a project's name link, and a recipe follows no other"
        for verb, *operands in self.RECIPES:
            for chosen, why in (("current", self.why("current")), ("viacurrent", link)):
                with self.subTest(verb=verb, chosen=chosen):
                    done = self.shell(self.typed(verb, chosen, *operands), self.top)
                    self.assertEqual(done.returncode, 2, done.stderr)
                    self.assertIn("refused: " + why, done.stderr)
                    self.assertIn("Nothing was followed or changed.", done.stderr)
                    self.assertEqual(self.lines(done), [self.form(verb), self.form("releases")])
                    self.assertEqual(self.held(places), before)
        self.assertFalse(self.asked.exists())

    EVERY = (("deploy", "acme", "12.9.9"), ("channel", "acme", "release"), ("status", "acme"), ("start", "acme"),
             ("stop", "acme"), ("monitor", "acme", "7"), ("releases",), ("promote",),
             ("bootstrap", "inputs.json", "fresh", "runtime"))

    def test_a_relative_instances_root_is_refused_as_it_stands_with_the_export_to_fill_in(self):
        """Review r2: a recipe runs from v12/python and the shell that typed it from elsewhere, so a relative
        BATON_INSTANCES_ROOT named two directories. Review r4, r5 and r6 (C-a) each found the export that was
        composed for it wrong for some value. Round 7 (owner 2026-12-17): none is composed. A value that is not
        absolute AS TYPED is refused as it stands by EVERY recipe, with the one export whose directory is to be
        filled in. A `~` that reaches a recipe was quoted, so no shell expanded it and nothing in Baton does
        ("if one uses ~ that's bash expansion"): it is a relative value like any other. HOME here is the
        directory that holds `instances`, so an expanded `~/instances` would have reached the installation."""
        from tools import instance_name
        place = self.installed("acme")
        os.symlink("acme", self.homes / "current")
        export = "export BATON_INSTANCES_ROOT=<absolute-directory>"
        for root in ("instances", "./instances/", "instances/current/..", "instances/current", "../" + self.top.name + "/instances",
                     "~/instances", "~/instances/", "~", "~root/x y", "~/current/..", "$HOME/instances"):
            for verb, *operands in self.EVERY:
                with self.subTest(root=root, verb=verb):
                    done = self.shell(shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), verb, *operands]),
                                      self.top, BATON_INSTANCES_ROOT=root, HOME=str(self.top))
                    self.assertEqual(done.returncode, 2, (verb, done.stderr))
                    self.assertIn("refused: BATON_INSTANCES_ROOT=" + repr(root) + " is not an absolute path.", done.stderr)
                    self.assertIn("Nothing was read, expanded or changed.", done.stderr)
                    self.assertEqual(self.lines(done), [export], (root, verb))
        self.assertNotIn("channel", json.loads(place.read_text()))
        self.assertFalse(self.asked.exists(), "a recipe ran through a root that was refused")
        # THE EXPORT, FILLED IN, IS THE WAY ON.
        line = filled(export, {"absolute-directory": str(self.homes)})
        done = self.shell(line + " && " + self.typed("channel", "acme", "release"), self.top, BATON_INSTANCES_ROOT="instances")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(instance.read(place)["channel"], "release")
        # The default root is this module's own text under the home directory, and is no typed value.
        self.assertEqual(instance_name.instances_root({"HOME": str(self.top)}), str(self.top / "baton-instances"))
        source = Path(instance_name.__file__).read_text()
        self.assertEqual(source.count("expanduser("), 1, "nothing typed is expanded: the one use is the home of the default root")
        self.assertNotIn("getcwd() if where is None else where, named", source, "a relative root is not resolved to say what it meant")

    def test_the_instances_root_is_resolved_once_and_validated_before_anything_under_it_is_read(self):
        """Review r3 (C-a, N1): BATON_INSTANCES_ROOT went through no check, so `<root>/current/..` and a link to
        it selected and listed installations through the retired link. The root is validated by the one walk
        left: a retired name among its components, or in the target of a link on it, refuses EVERY recipe before
        anything under it is read, and the printed export, filled in, is the way on."""
        place = self.installed("acme")
        legacy = self.installed(self.LEGACY)
        os.symlink(self.LEGACY, self.homes / "current")
        os.symlink("instances/current/..", self.top / "viaroot")         # a link whose target names the retired link
        os.symlink(self.homes, self.top / "20261231T000000Z")            # a link named like a timestamp
        os.symlink("loop-b", self.top / "loop-a")
        os.symlink("loop-a", self.top / "loop-b")
        (self.top / "runtime").mkdir()
        before = (place.read_bytes(), legacy.read_bytes(), sorted(os.listdir(self.homes)))
        rows = ((str(self.homes) + "/current/..", "names `current`, the retired instance link"),
                (str(self.homes / "current"), "names `current`, the retired instance link"),
                (str(self.top / "viaroot"), "leads through the link " + str(self.top / "viaroot") + " to `current`"),
                (str(self.top / "20261231T000000Z"), "names the timestamp 20261231T000000Z"),
                (str(self.homes / self.LEGACY), "names the timestamp " + self.LEGACY),
                (str(self.top / "loop-a"), "leads into a loop of links"))
        for root, why in rows:
            for verb, *operands in self.EVERY:
                with self.subTest(root=root, verb=verb):
                    done = self.shell(shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), verb, *operands]),
                                      self.top, BATON_INSTANCES_ROOT=root)
                    self.assertEqual(done.returncode, 2, (root, verb, done.stderr))
                    self.assertIn("refused: BATON_INSTANCES_ROOT=" + repr(root) + " " + why, done.stderr)
                    self.assertEqual(self.lines(done), ["export BATON_INSTANCES_ROOT=<absolute-directory>"], verb)
                    self.assertFalse(self.asked.exists(), "a recipe ran through a root that was refused")
        self.assertEqual((place.read_bytes(), legacy.read_bytes(), sorted(os.listdir(self.homes))), before)
        # The same refusal from the functions the tools call, and nothing listed through such a root.
        from tools import instance_name
        for root, _ in rows:
            with self.assertRaises(release.ReleaseRefusal):
                release.listing(base=self.base, environ={release.INSTANCES_ENV: root})
            with self.assertRaises(instance_name.Refusal):
                instance_name.select("acme", "status", environ={release.INSTANCES_ENV: root})
        # A root reached through an ordinary link is that link's real directory, resolved once: every printed
        # path and the listing name the real root.
        found = release.listing(base=self.base, environ={release.INSTANCES_ENV: str(self.top / "alias-root")})
        self.assertEqual(found["instances"], [])
        os.symlink("instances", self.top / "alias-root")
        found = release.listing(base=self.base, environ={release.INSTANCES_ENV: str(self.top / "alias-root") + "/"})
        self.assertEqual(found["instances_root"], str(self.homes))
        self.assertEqual([row["name"] for row in found["instances"]], [self.LEGACY, "acme"])
        self.assertEqual(found["retired_links"], [str(self.homes / "current")])
        done = self.shell("export BATON_INSTANCES_ROOT=<absolute-directory>".replace("<absolute-directory>", str(self.top / "alias-root"))
                          + " && " + self.typed("status", "acme"), self.top, BATON_INSTANCES_ROOT=rows[0][0])
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.asked.read_text(), self.SAID["status"].format(place) + "\n")

    def bootstrap(self, *operands, where=None):
        return self.shell(shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), "bootstrap",
                                      *[str(one) for one in operands]]), where or self.top)

    def test_the_bootstrap_project_is_a_project_name_over_the_same_table_and_the_printed_form_runs(self):
        """Rule B: PROJECT is a project name and nothing else. The same table of shapes, refused before anything
        is built, with the one line every refusal of this recipe prints: its fixed form. A DISTRO is named
        throughout, so no row ever builds; the inputs are absent, so the installer's own refusal, naming them by
        the absolute path the recipe resolved, is the proof a request reached it. Round 7: a link to an empty
        timestamp directory is no legacy installation, and nothing is installed through it."""
        from tools import instance_name
        places = self.layout()
        (self.top / "runtime").mkdir()
        inputs, distro = str(self.top / "inputs.json"), str(self.top / "runtime")
        # Where a name installs: its own directory, or for a legacy link the real path its records hold.
        for name, to in (("fresh", self.homes / "fresh"), ("empty", self.homes / "empty"), ("other", self.homes / "other"),
                         ("acme", self.homes / self.LEGACY)):
            self.assertEqual(instance_name.placement(name, None, str(self.top), self.environ), str(to / "instance"))
            # What the recipe hands the installer: the folder and the project, never the directory itself.
            self.assertEqual(instance_name.bootstrap_request(name, distro, "", str(self.top), self.environ),
                             ["--destination", str(self.homes), "--project", name])
        before = self.held(places)
        for chosen, reached in self.table():
            with self.subTest(project=chosen):
                done = self.bootstrap("inputs.json", chosen, "runtime", "--no-repositories")       # RELATIVE, typed in self.top
                if (reached is not None and chosen != "alias") or chosen in ("empty", "nosuch"):      # a project, or a name that is free
                    self.assertIn("there is no input document at " + inputs, done.stdout + done.stderr, chosen)
                    continue
                self.assertEqual(done.returncode, 2, done.stderr)
                why = (repr(chosen) + " begins with `-` in the PROJECT slot, which takes a project name; an installer option goes in EXTRA, after PROJECT and DISTRO" if chosen.startswith("-")
                       else self.why(chosen, installing=True))
                self.assertIn("refused: " + why, done.stderr)
                self.assertIn(". Nothing was followed, built or changed.\n", done.stderr)
                self.assertEqual(self.lines(done), [self.form("bootstrap")], (chosen, done.stderr))
                self.assertNotIn("there is no input document", done.stdout + done.stderr, "the installer was reached by a refused request")
                self.assertEqual(self.held(places), before, chosen)
                self.assertFalse(self.pwned.exists(), "a project was executed as shell source: " + chosen)
        # THE FORM, FILLED IN, RUNS from the filesystem root and reaches the installer. (Without a DISTRO the
        # recipe builds one; that build is recorded here, not run.)
        line = filled(self.form("bootstrap"), {"inputs.json": inputs, "project": "fresh"})
        self.assertEqual(subprocess.run(["bash", "-n", "-c", line]).returncode, 0, line)
        ran = self.shadowed(line)
        self.assertIn("there is no input document at " + inputs, ran.stdout + ran.stderr, line)
        self.assertIn("build", (self.top / "built.log").read_text())
        self.assertFalse((self.homes / "fresh").exists())
        self.assertFalse((self.homes / "nosuch").exists())
        self.assertEqual(os.listdir(self.homes / self.HOLLOW), [])

    def test_a_bootstrap_refusal_says_everything_wrong_and_prints_only_the_fixed_form(self):
        """Review r3, r4, r5 and r6 (C-d) each found a retry, rebuilt from the request, that was refused again or
        named another file. Round 7 (owner 2026-12-17): none is rebuilt. ONE check reads the whole request, one
        refusal says everything wrong with it, and what is printed is the recipe's fixed form, in which no word
        of the request appears whatever the request held: an option in a positional slot, a name that is none,
        a file called like shell source. `--example-inputs` installs nothing, so the recipe does not take it,
        and prints no document. The form, filled in, runs."""
        (self.top / "runtime").mkdir()
        odd, option = "in $(touch $PWNED);'x<y>.json", "-$(touch $PWNED)"
        NO = "--no-repositories"

        def slot(word, where):
            return (repr(word) + " begins with `-` in the " + where + " slot, which takes " + {"PROJECT": "a project name", "DISTRO": "a runtime directory"}[where]
                    + "; an installer option goes in EXTRA, after PROJECT and DISTRO")
        example = "--example-inputs prints an example document and installs nothing, so the recipe does not take it"
        cases = (((odd, NO), [slot(NO, "PROJECT")]),
                 ((odd, NO, "runtime", "--channel dev"), [slot(NO, "PROJECT")]),
                 ((odd, "fresh", NO), [slot(NO, "DISTRO")]),
                 ((odd, "current", NO), [slot(NO, "DISTRO"), self.why("current")]),
                 ((odd, "current", "runtime", NO + " " + NO + " --channel=release"), ["--no-repositories is given twice", self.why("current")]),
                 ((odd, option, option, option), [slot(option, "PROJECT"), slot(option, "DISTRO"), "'-$(touch' is not an option of the installer"]),
                 ((odd, "fresh", "runtime", NO + " 'unclosed"), ["is not a list of shell words (No closing quotation), so none of it was taken"]),
                 ((odd, "fresh", "runtime", "--example-inputs"), [example]),
                 ((odd, "fresh", "runtime", NO + " --example-inputs"), [example]),
                 ((odd, "", "", "--example-inputs"), [example]),
                 ((odd, "fresh", "runtime", "--example-inputs=1"), ["--example-inputs takes no value"]))
        for operands, said in cases:
            with self.subTest(operands=operands):
                done = self.bootstrap(*operands)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertEqual(done.stdout, "", "a refused request printed something as if it had run")
                for one in said:
                    self.assertIn(one, done.stderr)
                self.assertIn(". Nothing was followed, built or changed.\n", done.stderr)
                self.assertEqual(self.lines(done), [self.form("bootstrap")], done.stderr)
                self.assertFalse(self.pwned.exists())
        line = filled(self.form("bootstrap"), {"inputs.json": str(self.top / odd), "project": "fresh"})
        self.assertEqual(subprocess.run(["bash", "-n", "-c", line]).returncode, 0, line)
        ran = self.shadowed(line)
        self.assertIn("there is no input document at " + str(self.top / odd), ran.stdout + ran.stderr, line)
        self.assertFalse(self.pwned.exists())
        self.assertFalse((self.homes / "fresh").exists())

    def test_the_destination_is_the_folder_a_project_is_placed_in_and_a_refusal_prints_the_fixed_form(self):
        """Round 6 (owner 2026-12-17: "destination must be a folder in which project name is used to place it"):
        the instance is always <destination>/<project>/instance. Review r5 (3): EXTRA was appended to the
        installer's command line, so `--destination=<root>/current/instance` and the abbreviation `--dest`
        replaced the validated project's placement. ONE TABLE over every way of naming a destination, THROUGH
        `just` ITSELF and into the real installer: `--destination` in EXTRA names only the FOLDER, an
        abbreviation or a repeat or one of the recipe's own operands is refused. Round 7: every refusal prints
        the recipe's fixed form and nothing of the request, and that form, filled in, is run.

        The proof of WHERE each form installs is the installer's own refusal of a second runtime, which names
        the directory it was about to install into: the instance already standing under that folder."""
        places = self.layout()
        (self.top / "runtime").mkdir()
        (self.top / "inputs.json").write_text("{}")
        homes, top, inputs, distro = self.homes, self.top, str(self.top / "inputs.json"), str(self.top / "runtime")
        elsewhere = top / "elsewhere"                                   # holds `dev`
        self.installed("dev", homes=top / "~" / "kept")                 # a directory CALLED `~` where the command is typed
        self.installed("dev", homes=top / "home" / "kept")              # and what a shell would have made of `~/kept`
        self.installed("dev", homes=top / "sp ace")
        NO = "--no-repositories"

        def at(folder, project="dev"):
            return "there is already a runtime at " + str(Path(folder) / project / "instance" / "distro")

        taken = [("dev", "--destination=" + str(elsewhere) + " " + NO, at(elsewhere)),
                 ("dev", "--destination " + str(elsewhere) + " " + NO, at(elsewhere)),
                 ("dev", NO + " --destination elsewhere", at(elsewhere)),                   # relative: where it was typed
                 ("dev", "--destination ./elsewhere/../elsewhere/ " + NO, at(elsewhere)),
                 ("dev", "--destination '~/kept' " + NO, at(top / "~" / "kept")),         # a `~` is a directory called `~`
                 ("dev", "--destination='sp ace' " + NO, at(top / "sp ace")),
                 ("other", NO, at(homes, "other")),                                         # no destination: the instances root
                 ("acme", NO, at(homes, self.LEGACY))]                                      # the legacy link: the real path
        abbreviated = "{0!r} abbreviates --destination, and an option is taken only in full"
        retired = "the folder an installation is placed in is one real directory that no retired name leads to"
        own = " is the recipe's own operand (INPUTS, PROJECT, DISTRO) and is not taken from EXTRA"
        refused = [("dev", "--dest=" + str(elsewhere) + " " + NO, [abbreviated.format("--dest=" + str(elsewhere))]),
                   ("dev", "--dest " + str(elsewhere) + " " + NO, [abbreviated.format("--dest")]),
                   ("other", "--d elsewhere " + NO, ["'--d' abbreviates --destination or --distro", "'elsewhere' is not an option of the installer"]),
                   ("dev", "--destinatio='sp ace' " + NO, [abbreviated.format("--destinatio=sp ace")]),
                   # The review's own case: the instance directory of the retired link, as the destination.
                   ("dev", "--destination=" + str(homes / "current" / "instance") + " " + NO, ["names `current`, the retired instance link", retired]),
                   ("dev", "--destination " + str(homes / "current") + " " + NO, ["names `current`, the retired instance link", retired]),
                   ("dev", "--destination instances/current/.. " + NO, ["names `current`, the retired instance link", retired]),
                   ("dev", "--destination " + str(homes / self.LEGACY) + " " + NO, ["names the timestamp " + self.LEGACY, retired]),
                   ("dev", "--destination " + str(elsewhere) + " --destination " + str(homes) + " " + NO, ["--destination is given twice"]),
                   ("dev", "--destination=" + str(elsewhere) + " --project other " + NO, ["--project" + own]),
                   ("other", "--proj=acme " + NO, ["'--proj=acme' abbreviates --project", "--project" + own]),
                   ("other", "--inputs /nowhere.json --distro /nowhere " + NO, ["--inputs" + own, "--distro" + own]),
                   ("other", "--channel beta " + NO, ["--channel 'beta' is not one of dev, release"]),
                   ("other", "--bogus stray " + NO, ["'--bogus' is not an option of the installer", "'stray' is not an option of the installer"]),
                   ("other", NO + " --destination", ["--destination needs a value"]),
                   ("other", "--destination '' " + NO, ["--destination needs a value"]),
                   ("other", "--destination= " + NO, ["--destination needs a value"]),
                   ("other", NO + " 'unclosed", ["is not a list of shell words (No closing quotation)"]),
                   ("dev", "--destination " + str(elsewhere) + " --example-inputs", ["--example-inputs prints an example document and installs nothing"]),
                   ("", "--destination " + str(elsewhere) + " " + NO, ["--destination names the folder an installation is placed in, as <folder>/<project>/instance, and no project was named"]),
                   ("current", "--destination " + str(elsewhere) + " " + NO, [self.why("current")]),
                   ("a/b", "--dest=elsewhere " + NO, [abbreviated.format("--dest=elsewhere"), self.why("a/b")])]
        before = self.held(places)
        environ = {"HOME": str(top / "home")}
        for project, extra, reached in taken:
            with self.subTest(project=project, extra=extra):
                done = self.shell(self.typed("bootstrap", "inputs.json", project, "runtime", extra), top, **environ)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(reached, done.stdout + done.stderr)
        for project, extra, said in refused:
            with self.subTest(project=project, extra=extra):
                done = self.shell(self.typed("bootstrap", "inputs.json", project, "runtime", extra), top, **environ)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertEqual(done.stdout, "")
                self.assertIn("refused: ", done.stderr)
                for one in said:
                    self.assertIn(one, done.stderr)
                self.assertIn(". Nothing was followed, built or changed.\n", done.stderr)
                self.assertNotIn("there is already a runtime", done.stdout + done.stderr, "the installer was reached by a refused request")
                self.assertEqual(self.lines(done), [self.form("bootstrap")], done.stderr)
        # THE FORM, FILLED IN, RUNS from the filesystem root: it installs under the instances root, where `other` stands.
        line = filled(self.form("bootstrap"), {"inputs.json": inputs, "project": "other"})
        self.assertEqual(subprocess.run(["bash", "-n", "-c", line]).returncode, 0, line)
        ran = self.shadowed(line, **environ)
        self.assertIn("build", (top / "built.log").read_text())
        self.assertNotIn("refused: '", ran.stderr, line)
        self.assertNotIn("invalid project name", ran.stderr, line)
        self.assertEqual(self.held(places), before)
        for made in (homes / "dev", homes / "current" / "instance" / "dev", top / "x", Path("/x")):
            self.assertFalse(os.path.lexists(made), made)
        self.assertFalse(self.pwned.exists())

    def test_a_runtime_directory_that_is_no_runtime_is_refused_in_one_line_with_the_build_that_supplies_one(self):
        """Round 6b: an EMPTY DISTRO directory ended the installer in a traceback (`InstanceRefusal` from
        `instance.manifest`, raised through `bootstrap.main`). THROUGH THE RECIPE: one `refused:` line, nothing
        installed, and the fix it prints is this checkout's build recipe by absolute path with the directory it
        writes. That recipe is shown to be the build and is not run here (a test builds nothing;
        tests/tools/test_packaging owns the real bundle); the directory it names is the one the two-operand
        bootstrap itself builds and then installs from."""
        (self.top / "inputs.json").write_text("{}")
        (self.top / "runtime").mkdir()
        (self.top / "linked").mkdir()
        os.symlink("/etc/hostname", self.top / "linked" / "outside")              # a runtime that cannot be digested
        built = str(self.JUSTFILE.parent / "python" / "build" / "out" / "distro")
        fix = ". Nothing was installed or changed. Build one with `" + self.source + " build`, which writes " + built + ", and name that directory as the DISTRO."
        for distro, why in (("runtime", "the bundled runtime at " + str(self.top / "runtime") + " is empty"),
                            ("linked", "the bundled runtime at " + str(self.top / "linked") + " carries a link at outside pointing outside it")):
            with self.subTest(distro=distro):
                done = self.bootstrap("inputs.json", "fresh", distro, "--no-repositories")
                said = done.stdout + done.stderr
                self.assertEqual(done.returncode, 2, said)
                self.assertNotIn("Traceback", said)
                refused = [line for line in said.splitlines() if line.startswith("refused: ")]
                self.assertEqual(len(refused), 1, said)
                self.assertTrue(refused[0].startswith("refused: " + why), said)
                self.assertTrue(refused[0].endswith(fix), said)
                self.assertEqual([line for line in said.splitlines() if line.strip() and not line.startswith(("refused: ", "error: Recipe "))], [], said)
                self.assertFalse((self.homes / "fresh").exists())
        line = re.search(r"`(just --justfile \S+ build)`", refused[0]).group(1)
        self.assertEqual(line, self.source + " build")
        shown = self.shell(line.replace(" build", " --dry-run build"), self.top)       # the printed command IS the build
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("pyinstaller", shown.stderr)
        # 06I: no OUT is python/build, the directory `bootstrap` installs from; OUT is an argument, never source text.
        self.assertIn('if [[ -z "$OUT" ]]; then OUT_HERE="$PWD/build"', shown.stderr)
        self.assertIn('--distpath "$OUT_HERE/out"', shown.stderr)
        # And the directory the refusal names is the one the recipe itself builds and then installs from.
        recipe = self.shell(shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), "--dry-run", "bootstrap", "inputs.json", "fresh"]), self.top)
        self.assertEqual(recipe.returncode, 0, recipe.stderr)
        self.assertIn('just --justfile "$JUSTFILE" build\n', recipe.stderr)
        self.assertIn("DISTRO_HERE='" + str(self.JUSTFILE.parent) + "'/python/build/out/distro\n", recipe.stderr)   # `just` quotes its own directory
        self.assertEqual(built, str(self.JUSTFILE.parent) + "/python/build/out/distro")

    def test_a_relative_release_root_is_the_directory_where_it_was_typed(self):
        """Round 6b (owner 2026-12-17: expand early, pass full paths): a recipe runs the release tool from
        v12/python, so a relative BATON_RELEASE_ROOT named v12/python/<what was typed>. It is resolved ONCE, at
        the tool's entry, against the directory the command was typed in, and every recipe that reads the
        release root hands that directory on. THROUGH `just`, typed in a directory that is not the checkout."""
        from unittest import mock
        self.assertEqual(self.base, self.top / "opt-baton")
        (self.top / "deep" / "sub").mkdir(parents=True)
        os.symlink("deep/sub", self.top / "hop")                 # `hop/..` is `deep`, as a shell reads it
        os.symlink("../opt-baton", self.top / "deep" / "opt")
        for typed in ("opt-baton", "./opt-baton/", "instances/../opt-baton", "hop/../opt", str(self.base)):
            with self.subTest(root=typed):
                done = self.shell(self.source + " releases", self.top, BATON_RELEASE_ROOT=typed)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("release root " + str(self.base) + " ", done.stdout)
                self.assertIn("\n  " + VERSION + " ", done.stdout)
        # Nothing expands a `~`: quoted, it is a directory called `~`, where the command was typed.
        done = self.shell(self.source + " releases", self.top, BATON_RELEASE_ROOT="~/opt-baton", HOME=str(self.top))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("release root " + str(self.top / "~" / "opt-baton") + "\n", done.stdout)
        self.assertNotIn(VERSION, done.stdout)
        self.assertFalse((_DISTRIBUTION / "opt-baton").exists() or (_DISTRIBUTION / "~").exists())
        # EVERY recipe that reads the release root says where it was typed.
        for recipe in (("build", "0123abc"), ("release",), ("deploy", "acme", "12.9.9"), ("releases",),
                       ("batch-evidence", "log", "checkout"), ("channel", "acme", "dev")):
            shown = self.shell(shlex.join([self.just_program, "--justfile", str(self.JUSTFILE), "--dry-run", *recipe]), self.top)
            self.assertEqual(shown.returncode, 0, shown.stderr)
            verb = "-m tools.release " + {"batch-evidence": "evidence"}.get(recipe[0], recipe[0]) + " --where "
            # 06I: build, release and batch-evidence hand it on through the script's own WHERE variable.
            self.assertTrue(verb + "'" + str(self.top) + "'" in shown.stderr
                            or (verb + '"$WHERE"' in shown.stderr and "WHERE='" + str(self.top) + "'\n" in shown.stderr), (recipe, shown.stderr))
        self.assertIn("a relative one is read once, as the\ndirectory it names where you typed the command", (self.JUSTFILE.parent / "docs" / "RELEASING.md").read_text())
        # The tool itself: one resolution, of `--root` or the variable, and the verbs are handed the result.
        self.assertEqual(release.root(None, {release.ROOT_ENV: "opt-baton"}, str(self.top)), self.base)
        self.assertEqual(release.root("opt-baton", {release.ROOT_ENV: "/elsewhere"}, str(self.top)), self.base)
        self.assertEqual(release.root(None, {release.ROOT_ENV: "hop/../opt"}, str(self.top)), self.base)
        self.assertEqual(release.root(None, {release.ROOT_ENV: "~/x"}, str(self.top)), self.top / "~" / "x")
        self.assertEqual(release.root(None, {release.ROOT_ENV: "/abs/root"}, str(self.top)), Path("/abs/root"))
        with mock.patch.dict(os.environ, {"HOME": str(self.top / "home")}):
            self.assertEqual(release.root(None, {}, str(self.top)), self.top / "home" / "opt" / "baton")
        environ = {release.ROOT_ENV: "opt-baton", release.INSTANCES_ENV: str(self.homes)}
        for verb, argv, owner in (("build", ["build", "--where", str(self.top), "0123abc", "--repository", str(self.top)], "build"),
                                  ("release", ["release", "--where", str(self.top), "--repository", str(self.top)], "release"),
                                  ("evidence", ["evidence", "--where", str(self.top), "log", "checkout"], "record_evidence")):
            with mock.patch.object(release, owner, return_value={}) as called:
                self.assertEqual(release.main(argv, stream=self.stream, run=self.run, environ=environ), 0, verb)
            self.assertEqual(called.call_args.kwargs["base"], self.base, verb)
        # And a real deploy, in this process, whose own directory is not where the root was typed.
        place = self.instance(name="acme")
        self.assertNotEqual(os.getcwd(), str(self.top))
        self.assertEqual(release.main(["deploy", "--where", str(self.top), "--", "acme", VERSION], stream=self.stream, run=self.run,
                                      environ=environ), 0, self.stream.getvalue())
        self.assertEqual(instance.read(place)["identity"]["release"], VERSION)

    def test_bootstrap_reads_relative_file_operands_where_they_were_typed(self):
        """Review r2 (C-d): `just --justfile <abs> bootstrap inputs.json ...` typed at the repository root, or
        anywhere, means that directory's inputs.json, not v12/'s. And a repeat on a project whose legacy link
        names a timestamp directory reaches the helper as the installation's REAL path, the one its records hold."""
        places = self.layout()
        (self.top / "runtime").mkdir()
        done = self.bootstrap("inputs.json", where=self.top)
        self.assertIn("there is no input document at " + str(self.top / "inputs.json"), done.stdout + done.stderr)
        (self.top / "inputs.json").write_text("{}")
        done = self.bootstrap("inputs.json", "fresh", "absent-runtime", where=self.top)
        self.assertIn("no built runtime at " + str(self.top / "absent-runtime"), done.stdout + done.stderr)
        self.assertFalse((self.homes / "fresh").exists())
        done = self.bootstrap("inputs.json", "acme", "runtime", "--no-repositories", where=self.top)
        said = done.stdout + done.stderr
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("there is already a runtime at " + str(places["legacy"].parent / "distro"), said)
        self.assertNotIn(str(self.homes / "acme" / "instance"), said)


class TheInstallerPlacesAProjectInItsDestination(unittest.TestCase):
    """061 round 6 (owner 2026-12-17: "destination must be a folder in which project name is used to place it. this
    means project name must be a valid dir-name"): THE INSTALLER ITSELF, `instance bootstrap`, which a release
    team runs with no recipe in front of it. `--project` installs, `--destination` names only the folder (the
    instances root without one), and the instance directory is always <destination>/<project>/instance. An
    option is taken in full and once. Round 7 (owner 2026-12-17): a refusal says what is wrong and prints this
    command's fixed form; nothing that was typed is put back into it, and filled in it is run here, through
    the same `main`. Round 8: it is the installer's entry in the one table, `instance_name.FORMS`, complete with
    the repository a bundle has to be named, and the parser's own refusals print it too.

    WHERE it installs is read at the admission, the first step that is handed the directory; admission is
    stopped there, so nothing is installed."""

    def setUp(self):
        from unittest import mock
        self.top = Path(tempfile.mkdtemp(prefix="installer-"))
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.homes = self.top / "instances"
        (self.homes / "20261201T000000Z" / "instance").mkdir(parents=True)
        (self.homes / "20261201T000000Z" / "instance" / instance.FILENAME).write_text("{}")
        os.symlink("20261201T000000Z", self.homes / "acme")              # a legacy project link
        os.symlink("20261201T000000Z", self.homes / "current")           # the retired link
        (self.homes / "other" / "instance").mkdir(parents=True)
        (self.homes / "other" / "instance" / instance.FILENAME).write_text("{}")
        os.symlink("other", self.homes / "alias")
        (self.homes / "plain").write_text("")
        (self.homes / "broken").mkdir()
        os.symlink("../other/instance", self.homes / "broken" / "instance")
        (self.homes / "20261207T000000Z").mkdir()
        os.symlink("20261207T000000Z", self.homes / "hollow")            # a timestamp directory that holds no installation
        self.inputs = self.top / "inputs.json"
        self.inputs.write_text("{}")
        self.environ = {"BATON_INSTANCES_ROOT": str(self.homes), "HOME": str(self.top / "home")}
        for patch in (mock.patch.dict(os.environ, self.environ), mock.patch.object(os, "getcwd", lambda: str(self.top))):
            patch.start()
            self.addCleanup(patch.stop)

    def main(self, *argv):
        """(exit code, what was printed, the directory admission was handed or None)."""
        from unittest import mock
        from tools import bootstrap
        seen, out = [], io.StringIO()

        def admit(destination, distro):
            seen.append(destination)
            raise bootstrap.BootstrapRefusal("stopped at the admission of " + destination)
        with mock.patch.object(bootstrap, "admit", admit), mock.patch.object(bootstrap, "credential_preflight"), \
                mock.patch.object(bootstrap, "_routing_preflight"), mock.patch.object(sys, "stderr", io.StringIO()) as said:
            try:
                code = bootstrap.main([str(one) for one in argv], stream=out)
            except SystemExit as stopped:                 # the parser's own refusal, from source
                code = stopped.code
        return code, out.getvalue() + said.getvalue(), (seen or [None])[0]

    def lines(self, said):
        """The commands a refusal of the installer prints: it is one line, each command between backticks."""
        self.assertEqual(len(said.strip().splitlines()), 1, said)
        return re.findall(r": `((?:baton-v12-stack|export) [^`]*)`\.", said)

    FORM = "baton-v12-stack instance bootstrap --inputs <inputs.json> --project <project> --repository-source <repository>"
    LABEL = " The command, replacing <inputs.json>, <project> and <repository>: `" + FORM + "`."

    def rerun(self, line, **fills):
        """A printed line, completed and run: the words after `baton-v12-stack instance bootstrap`, through `main`."""
        whole = filled(line, fills)
        self.assertEqual(subprocess.run(["bash", "-n", "-c", whole]).returncode, 0, whole)
        words = shlex.split(whole)
        self.assertEqual(words[:3], ["baton-v12-stack", "instance", "bootstrap"], line)
        return self.main(*words[3:])

    def test_the_recipes_reading_of_EXTRA_is_the_installers_own_option_table(self):
        """`instance_name.INSTALLER` is how `just bootstrap` reads EXTRA; it is this parser's table, and a new
        option of the installer fails here until the recipe knows it."""
        from tools import bootstrap, instance_name
        parser = bootstrap.arguments()
        self.assertFalse(parser.allow_abbrev)
        table = {}
        for action in parser._actions:
            if action.option_strings != ["-h", "--help"]:
                self.assertEqual(len(action.option_strings), 1, action.option_strings)
                table[action.option_strings[0]] = None if action.nargs == 0 else tuple(action.choices or ())
                self.assertTrue(action.nargs == 0 or isinstance(action, bootstrap._Once), action.option_strings)
        self.assertEqual(table, instance_name.INSTALLER)
        self.assertTrue(set(instance_name.OPERANDS) <= set(table))

    def test_the_instance_is_always_destination_project_instance(self):
        elsewhere = self.top / "elsewhere"
        for words, to in ((("--project", "fresh"), self.homes / "fresh"),                                     # the instances root
                          (("--project", "acme"), self.homes / "20261201T000000Z"),                           # the legacy link: its real path
                          (("--project", "other"), self.homes / "other"),
                          (("--destination", elsewhere, "--project", "fresh"), elsewhere / "fresh"),
                          (("--destination=" + str(elsewhere), "--project=fresh"), elsewhere / "fresh"),
                          (("--project", "fresh", "--destination", "elsewhere/sub/.."), elsewhere / "fresh"),   # relative: where it was typed
                          (("--destination", "~/kept", "--project", "fresh"), self.top / "~" / "kept" / "fresh"),   # a `~` is never expanded
                          (("--destination", str(self.homes) + "/", "--project", "0.b_c-d"), self.homes / "0.b_c-d")):
            with self.subTest(words=words):
                code, said, admitted = self.main("--inputs", self.inputs, *words, "--no-repositories")
                self.assertEqual(code, 2, said)
                self.assertEqual(admitted, str(to / "instance"), said)
        with unittest.mock.patch.dict(os.environ, {"BATON_INSTANCES_ROOT": ""}):          # no root named: ~/baton-instances
            self.assertEqual(self.main("--inputs", self.inputs, "--project", "fresh", "--no-repositories")[2],
                             str(self.top / "home" / "baton-instances" / "fresh" / "instance"))
        # Without a project nothing is installed: the one-operand repeat composes in place, as it did.
        from tools import bootstrap
        self.assertIsNone(bootstrap.placed(bootstrap.arguments().parse_args(["--inputs", str(self.inputs)])))

    def test_an_option_is_taken_in_full_and_once(self):
        """Review r5 (3): `--dest` reached the installer as `--destination` and replaced the validated one. An
        abbreviation is no option now, and a second `--destination` is refused rather than the one that wins."""
        elsewhere = str(self.top / "elsewhere")
        for words, why in ((("--dest", elsewhere, "--project", "fresh"), "unrecognized arguments: --dest"),
                           (("--dest=" + elsewhere, "--project", "fresh"), "unrecognized arguments: --dest="),
                           (("--destination", elsewhere, "--project", "fresh", "--dest", str(self.homes / "current")), "unrecognized arguments: --dest"),
                           (("--destination", elsewhere, "--proj", "fresh"), "unrecognized arguments: --proj"),
                           (("--destination", elsewhere, "--project", "fresh", "--no-repo"), "unrecognized arguments: --no-repo"),
                           (("--destination", elsewhere, "--destination", str(self.homes), "--project", "fresh"), "--destination is given twice"),
                           (("--destination=" + elsewhere, "--project", "fresh", "--destination=" + str(self.homes / "current" / "instance")),
                            "--destination is given twice"),
                           (("--project", "fresh", "--project", "other"), "--project is given twice"),
                           (("--destination", "", "--project", "fresh"), "--destination needs a value"),
                           (("--destination=", "--project", "fresh"), "--destination needs a value"),
                           (("--project", ""), "--project needs a value"),
                           (("--project", "fresh", "--channel", "dev", "--channel", "release"), "--channel is given twice"),
                           (("--project", "fresh", "--distro", "/a", "--distro", "/b"), "--distro is given twice")):
            with self.subTest(words=words):
                code, said, admitted = self.main("--inputs", self.inputs, *words)
                self.assertEqual(code, 2, said)
                self.assertIn(why, said)
                self.assertIsNone(admitted, "the installer went on with " + repr(words))
                # Round 8 (review r7, C-d): THE PARSER'S OWN REFUSALS PRINT THE FIXED FORM TOO.
                self.assertTrue(said.rstrip().endswith("." + self.LABEL), said)
        # Round 8: A FLAG IS GIVEN ONCE TOO, like every other option (DESIGN's once-only rule).
        for words, why in ((("--project", "fresh", "--no-repositories", "--no-repositories"), "--no-repositories is given twice"),
                           (("--example-inputs", "--example-inputs"), "--example-inputs is given twice")):
            with self.subTest(words=words):
                code, said, admitted = self.main(*(("--inputs", self.inputs) if "--project" in words else ()), *words)
                self.assertEqual((code, admitted), (2, None), said)
                self.assertIn(why + "; each option is taken once", said)
                self.assertTrue(said.rstrip().endswith("." + self.LABEL), said)
                self.assertNotIn('"schema"', said)
        code, said, admitted = self.main("--inputs", self.inputs, "--project", "fresh", "--no-repositories")      # once is taken
        self.assertEqual(admitted, str(self.homes / "fresh" / "instance"), said)
        code, said, _ = self.main("--inputs", self.inputs, "--inputs", self.inputs)
        self.assertEqual(code, 2, said)
        self.assertIn("--inputs is given twice", said)
        code, said, _ = self.main("--project", "fresh")
        self.assertEqual(code, 2, said)
        self.assertIn("the following arguments are required: --inputs", said)
        self.assertTrue(said.rstrip().endswith("." + self.LABEL), said)
        self.assertFalse((self.top / "elsewhere").exists())

    def test_a_runtime_that_is_none_is_a_refusal_and_not_an_exception(self):
        """Round 6b: `instance.manifest` refuses an empty or undigestible runtime with its own exception, which
        `main` did not catch. The admission says it as this command's refusal, with the way on: from a checkout
        the build and where it writes; from an installed bundle, which builds nothing, the bundle itself."""
        from unittest import mock
        from tools import bootstrap, instance_name, stack_command
        empty = self.top / "empty-runtime"
        empty.mkdir()
        destination = str(self.top / "elsewhere" / "fresh" / "instance")
        with self.assertRaises(bootstrap.BootstrapRefusal) as refused:
            bootstrap.admit(destination, str(empty))
        said = str(refused.exception)
        self.assertEqual(len(said.splitlines()), 1, said)
        self.assertTrue(said.startswith("the bundled runtime at " + str(empty) + " is empty. Nothing was installed or changed. Build one with `"
                                        + instance_name.command(["build"]) + "`, which writes "), said)
        self.assertTrue(said.endswith("/python/build/out/distro, and name that directory as the DISTRO."), said)
        with mock.patch.object(stack_command, "frozen", lambda: True), self.assertRaises(bootstrap.BootstrapRefusal) as refused:
            bootstrap.admit(destination, str(empty))
        self.assertEqual(str(refused.exception), "the bundled runtime at " + str(empty) + " is empty. Nothing was installed or changed. Leave "
                         "--distro out to install the bundle this command runs from, or name the `distro` directory of another unpacked release.")
        self.assertNotIn("just ", str(refused.exception))
        # Through `main`: exit 2 and one line, where there was a traceback.
        out = io.StringIO()
        with mock.patch.object(bootstrap, "credential_preflight"), mock.patch.object(bootstrap, "_routing_preflight"):
            code = bootstrap.main(["--inputs", str(self.inputs), "--destination", str(self.top / "elsewhere"), "--project", "fresh",
                                   "--distro", str(empty), "--no-repositories"], stream=out)
        self.assertEqual(code, 2, out.getvalue())
        self.assertTrue(out.getvalue().startswith("refused: the bundled runtime at " + str(empty) + " is empty. Nothing was installed"), out.getvalue())
        self.assertEqual(len(out.getvalue().strip().splitlines()), 1, out.getvalue())
        self.assertFalse((self.top / "elsewhere").exists())

    def test_every_refusal_of_a_placement_says_why_and_prints_the_fixed_form(self):
        elsewhere = self.top / "elsewhere"
        named = " (a project name is one directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current')"
        path = ": it is a path, and a project is named, never located" + named
        retired = "names `current`, the retired instance link"
        other = ("--destination", elsewhere)
        legacy = " is not a project's name link, and a recipe follows no other"
        rows = (
            # A destination with no project.
            (other, "--destination names the folder an installation is placed in, as <folder>/<project>/instance, and no project was named"),
            (("--destination", "elsewhere"), "no project was named"),
            # A project that is no single directory name, in any folder.
            (("--project", "current"), "invalid project name 'current': `current` is the retired instance link's name, which no recipe takes or follows" + named),
            ((*other, "--project", "current"), "invalid project name 'current': `current` is the retired instance link's name"),
            (("--project", "a/b"), "invalid project name 'a/b'" + path),
            (("--project", ".."), "invalid project name '..'" + path),
            (("--project", "."), "invalid project name '.'" + path),
            (("--project", "/"), "invalid project name '/'" + path),
            (("--project", str(elsewhere / "fresh")), "/elsewhere/fresh'" + path),
            (("--project", "Fresh"), "invalid project name 'Fresh': it does not start with a lowercase letter or a digit" + named),
            (("--project", "fresh\n"), "invalid project name 'fresh\\n': it has a character other than lowercase letters, digits, `.`, `_` and `-`" + named),
            (("--project=-fresh",), "invalid project name '-fresh': it does not start with a lowercase letter or a digit" + named),
            (("--project", "a" * 64), ": it is longer than 63 characters" + named),
            (("--project", "20261201T000000Z"), "invalid project name '20261201T000000Z': a timestamp is the retired way to name an instance" + named),
            # A folder a retired name leads to.
            (("--destination", self.homes / "current", "--project", "fresh"), retired),
            (("--destination", str(self.homes / "current" / "instance"), "--project", "fresh"), retired),
            (("--destination", "instances/current/..", "--project", "fresh"), retired),
            (("--destination", self.homes / "20261201T000000Z", "--project", "fresh"), "names the timestamp 20261201T000000Z"),
            # What stands under the project's name is no place to install: a file, an `instance` that is a link, a
            # link to a project's directory, and (round 7) a link to a timestamp directory that holds no installation.
            (("--project", "plain"), str(self.homes / "plain") + " is neither a directory nor a project's name link"),
            (("--project", "broken"), str(self.homes / "broken" / "instance") + " is a link, and nothing is installed through a link but a project's name link"),
            # 08D: a team name is no project directory; a later release installs under its own new project name.
            (("--project", "alias"), str(self.homes / "alias") + " is a team name, the link to other, and an installation goes into its project's own directory"),
            (("--project", "hollow"), "the link " + str(self.homes / "hollow") + legacy),
        )
        for words, why in rows:
            with self.subTest(words=words):
                code, said, admitted = self.main("--inputs", "inputs.json", *words, "--channel", "release", "--no-repositories")
                self.assertEqual(code, 2, said)
                self.assertIn("refused: ", said)
                self.assertIn(why, said)
                self.assertIn(". Nothing was followed, built or changed. ", said)
                self.assertIsNone(admitted, said)
                # THE FIXED FORM, whatever was typed: neither the folder, the channel nor the option is in it.
                self.assertEqual(self.lines(said), [self.FORM], said)
                self.assertTrue(said.rstrip().endswith(self.LABEL), said)
        # Filled in, it runs, and installs under the instances root.
        code, again, admitted = self.rerun(self.FORM, **{"inputs.json": str(self.inputs), "project": "fresh", "repository": repository(self.top / "project")})
        self.assertEqual(admitted, str(self.homes / "fresh" / "instance"), again)
        # A root that is not absolute as typed: its own export, with the directory to fill in, then the form.
        with unittest.mock.patch.dict(os.environ, {"BATON_INSTANCES_ROOT": "~/instances"}):
            code, said, admitted = self.main("--inputs", "inputs.json", "--project", "fresh")
        self.assertEqual((code, admitted), (2, None), said)
        self.assertIn("refused: BATON_INSTANCES_ROOT='~/instances' is not an absolute path.", said)
        self.assertEqual(self.lines(said), ["export BATON_INSTANCES_ROOT=<absolute-directory>", self.FORM], said)
        self.assertFalse(elsewhere.exists())
        self.assertFalse((self.homes / "fresh").exists())
        self.assertEqual(os.listdir(self.homes / "20261207T000000Z"), [])

    def test_a_team_name_is_checked_before_anything_is_installed(self):
        """08D (finding D51): `--team` is checked with the placement, before the first effect: a team name follows the
        project-name rule, is no instance directory's own name, and is absent or a link to an installation beside it
        (the team's earlier instance, which `job load` moves it from). Without --project it is refused."""
        rows = ((("--project", "fresh", "--team", "plain"), str(self.homes / "plain") + " is a real directory or file, so it is no team name"),
                (("--project", "fresh", "--team", "other"), str(self.homes / "other") + " is a real directory or file"),
                (("--project", "fresh", "--team", "fresh"), "the team name 'fresh' is the name of the instance's own directory"),
                (("--project", "fresh", "--team", "Team"), "invalid team name 'Team': a team name follows the project-name rule; it does not start"),
                (("--project", "fresh", "--team", "current"), "invalid team name 'current'"),
                (("--project", "fresh", "--team", "hollow"), "the link " + str(self.homes / "hollow") + " names '20261207T000000Z', which is no installation directory beside it"),
                (("--team", "acme"), "--team names the team's live instance, and is recorded when an instance is installed, so it goes with --project"))
        for words, why in rows:
            with self.subTest(words=words):
                code, said, admitted = self.main("--inputs", "inputs.json", *words, "--no-repositories")
                self.assertEqual((code, admitted), (2, None), said)
                self.assertIn("refused: ", said)
                self.assertIn(why, said)
        for team in ("newteam", "alias", "acme"):        # absent, or a name link to the team's earlier instance
            with self.subTest(team=team):
                code, said, admitted = self.main("--inputs", "inputs.json", "--project", "fresh", "--team", team, "--no-repositories")
                self.assertEqual(admitted, str(self.homes / "fresh" / "instance"), said)
        self.assertFalse(os.path.lexists(self.homes / "newteam"))

    def test_the_team_name_is_made_moved_and_read_in_one_step(self):
        """08D: `name_instance` is the one move of a team name: made when absent, replaced by renaming a new link over
        it, never a directory; `predecessor` is what a later install records. `team_target` reads what the name
        names through the one validated resolver; every recipe selects through the name
        by its real path; the installer makes an absent name and leaves the earlier instance's to `job load`."""
        from tools import bootstrap, instance_name
        (self.homes / "newer" / "instance").mkdir(parents=True)
        (self.homes / "newer" / "instance" / instance.FILENAME).write_text("{}")
        other, newer = str(self.homes / "other" / "instance"), str(self.homes / "newer" / "instance")
        out = io.StringIO()
        bootstrap.team_step(other, "team1", out)
        self.assertEqual(os.readlink(self.homes / "team1"), "other")
        self.assertEqual(out.getvalue(), "team name     " + str(self.homes / "team1") + " -> other (the team's live instance)\n")
        self.assertEqual(instance_name.name_instance(other, "team1"), "other")
        self.assertEqual(instance_name.team_target(other, "team1"), (str(self.homes / "team1"), str(self.homes / "other")))
        self.assertIsNone(instance_name.predecessor(other, "team1"))
        out = io.StringIO()
        bootstrap.team_step(newer, "team1", out)                     # a later release: the name stays until the load
        self.assertEqual(os.readlink(self.homes / "team1"), "other")
        self.assertIn(" still names other; `job load` on this instance moves it here, once other is stopped", out.getvalue())
        self.assertEqual(instance_name.predecessor(newer, "team1"), "other", "what a later install records")
        self.assertEqual(instance_name.name_instance(newer, "team1"), "other")
        self.assertEqual(os.readlink(self.homes / "team1"), "newer")
        self.assertEqual(instance_name.team_target(other, "team1"), (str(self.homes / "team1"), str(self.homes / "newer")))
        self.assertIsNone(instance_name.predecessor(newer, "team1"))
        self.assertEqual(instance_name.team_target(other, None)[1], None)
        self.assertEqual(instance_name.select("team1", "status", self.environ).place, os.path.join(newer, instance.FILENAME))
        self.assertEqual([one for one in os.listdir(self.homes) if one.startswith(".")], [])
        for team, why in (("plain", "is a real directory or file"), ("hollow", "which is no installation directory beside it"),
                          ("current", "invalid team name 'current'"), ("other", "is the name of the instance's own directory")):
            with self.subTest(team=team), self.assertRaises(instance_name.Refusal) as refused:
                instance_name.name_instance(other, team)
            self.assertIn(why, refused.exception.why)
        self.assertEqual((self.homes / "plain").read_text(), "")

    def test_the_example_document_is_printed_alone_and_never_beside_an_installation(self):
        """Round 7 (review r6): `--example-inputs` beside an installation's options answered with the example
        document and exit 0, and installed nothing. It prints a document and installs nothing, so it is given
        alone; with anything else it is refused, and prints no document."""
        code, said, admitted = self.main("--example-inputs")
        self.assertEqual((code, admitted), (0, None), said)
        self.assertEqual(json.loads(said)["schema"], "baton.v12.stack-bootstrap/1")
        for words in (("--project", "fresh"), ("--destination", self.top / "elsewhere", "--project", "fresh"), ("--inputs", self.inputs),
                      ("--no-repositories",), ("--channel", "release"), ("--distro", self.top), ("--repository-source", self.top)):
            for order in ((*words, "--example-inputs"), ("--example-inputs", *words)):
                with self.subTest(words=order):
                    code, said, admitted = self.main(*order)
                    self.assertEqual((code, admitted), (2, None), said)
                    self.assertIn("--example-inputs prints an example inputs document and installs nothing; give it alone." + self.LABEL, said)
                    self.assertNotIn('"schema"', said)
        self.assertFalse((self.homes / "fresh").exists())



class EveryGeneratedCommandQuotesItsOperands(unittest.TestCase):
    """061 review r3 (N2): ONE hostile-but-valid path through EVERY generator of a command Baton prints or writes
    into a script, each output parsed by a shell: `bash -n` takes it as whole commands, `shlex.split` gives the
    hostile path back as exactly one word, and where the output is a script it is RUN and nothing in the path
    is executed. A checkout, an instance and a file may be called anything; the project name alone is
    restricted (N1), and these lines are quoted anyway."""

    HOSTILE = "team $(touch $PWNED);`touch $PWNED` 'q\" & x"

    def setUp(self):
        self.top = Path(tempfile.mkdtemp(prefix="quoted-"))
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.pwned = self.top / "pwned"
        self.here = self.top / self.HOSTILE
        self.here.mkdir()
        self.just_program = shutil.which("just")
        if self.just_program is None:
            raise AssertionError("`just` is not on PATH; this case runs a generated justfile.")

    def shell(self, *argv, cwd="/"):
        return subprocess.run(list(argv), capture_output=True, text=True, timeout=60, cwd=str(cwd),
                              env={**os.environ, "PWNED": str(self.pwned)})

    def parsed(self, source, line, *words):
        """`line` is one shell command whose words include each of `words` whole."""
        self.assertEqual(self.shell("bash", "-n", "-c", line).returncode, 0, (source, line))
        echoed = self.shell("bash", "-c", "printf '%s\\n' " + line.replace("&&", "'&&'").split("   #")[0])
        self.assertEqual(echoed.returncode, 0, (source, line, echoed.stderr))
        self.assertFalse(self.pwned.exists(), "bash executed part of an operand of " + source + ": " + line)
        split = shlex.split(line, comments=True)
        self.assertEqual(echoed.stdout.split("\n")[:-1], "\n".join(split).split("\n"), (source, line))
        for word in words:
            self.assertIn(str(word), split, (source, line))

    def test_a_hostile_path_is_one_word_in_every_printed_command_and_generated_script(self):
        from unittest import mock
        from tools import bootstrap, credential_broker, environment, instance_name, replace_run, stack
        hostile, justfile = str(self.here), str(self.here / "justfile")
        places = instance.layout(str(self.here / "instance"))
        # 1. The one maker of every source recipe line, and every tool that prints through it, in a checkout
        #    whose own path is the hostile one.
        with mock.patch.object(instance_name, "source_justfile", lambda: justfile):
            made = {"instance_name.command": instance_name.command(["deploy", hostile, "in " + self.HOSTILE + ".json"]),
                    "release._just": release._just("releases"),
                    "environment._just": environment._just("setup", hostile),
                    "stack._lifecycle": stack._lifecycle("start"),
                    "parallel_test.group_command": instance_name.command(["test-group", self.HOSTILE])}
            for source, line in made.items():
                self.parsed(source, line, justfile)
            self.parsed("instance_name.command", made["instance_name.command"], hostile, "in " + self.HOSTILE + ".json")
            hint = instance_name.form("channel")[1]
            self.parsed("instance.channel hint", filled(hint, {"project": "p", "dev|release": "dev"}), justfile, "p", "dev")
            # A word of the maker's caller is quoted WHATEVER IT LOOKS LIKE (review r4, C-d): only this module's own
            # fill-in words are printed bare, and they are a type, not a spelling.
            self.assertEqual(instance_name.command(["deploy", "<project>", "my<dev>.json", instance_name.PROJECT], justfile).split(" ")[-3:],
                             ["'<project>'", "'my<dev>.json'", "<project>"])
            self.assertNotIn("just ", credential_broker._contract_fix(2))
            # 2. Every exit of every refusal: the selector, the bootstrap, promote, and the root. ROUND 7: each is a
            #    fixed form, so NOTHING THAT WAS TYPED IS IN ANY OF THEM, hostile or not; the one hostile text left
            #    is where this checkout and the instances root are, each one quoted word.
            homes = self.here / "instances"
            (homes / self.HOSTILE / "instance").mkdir(parents=True)
            (homes / self.HOSTILE / "instance" / instance.FILENAME).write_text("{}")
            (homes / "20261201T000000Z" / "instance").mkdir(parents=True)
            (homes / "20261201T000000Z" / "instance" / instance.FILENAME).write_text("{}")
            os.symlink("20261201T000000Z", homes / "current")
            os.symlink(self.HOSTILE, homes / "Wrong Name")
            os.symlink(self.HOSTILE, homes / "wrong")
            (homes / "linked").mkdir()
            os.symlink("../20261201T000000Z/instance", homes / "linked" / "instance")
            environ = {instance_name.INSTANCES_ENV: str(homes)}
            refusals, typed = [], ("nothing $(touch $PWNED)", "run $(touch $PWNED)", "kept $(touch", "src $(touch", "Wrong Name", "linked", "<dev>")
            for chosen in (self.HOSTILE, "Wrong Name", "wrong", "linked", "current", "current\n", "20261201T000000Z",
                           "nothing $(touch $PWNED)", "my<dev>", str(homes / self.HOSTILE / "instance"),
                           str(homes / "current" / "instance")):
                for verb in instance_name.VERBS:
                    with self.assertRaises(instance_name.Refusal) as refused:
                        instance_name.select(chosen, verb, environ)
                    refusals.append(("select " + chosen, refused.exception))
                    self.assertEqual([line for _, line in refused.exception.printed()], [instance_name.form(verb)[1], instance_name.form("releases")[1]])
                for extra in ("--no-repositories", "--dest " + shlex.quote("kept $(touch $PWNED)") + " --repository-source " + shlex.quote("src $(touch $PWNED)")):
                    with self.assertRaises(instance_name.Refusal) as refused:
                        instance_name.bootstrap_request(chosen, os.path.join(hostile, "run $(touch $PWNED)"), extra, hostile, environ)
                    refusals.append(("bootstrap " + chosen, refused.exception))
                    self.assertEqual([line for _, line in refused.exception.printed()], [instance_name.form("bootstrap")[1]])
            refusals.append(("promote", instance_name.promote(environ)))
            for root in ("instances", "~/x $(touch $PWNED)", str(homes / "current")):
                with self.assertRaises(instance_name.Refusal) as refused:
                    instance_name.instances_root({instance_name.INSTANCES_ENV: root})
                refusals.append(("root " + root, refused.exception))
                self.assertEqual([line for _, line in refused.exception.printed()], ["export BATON_INSTANCES_ROOT=<absolute-directory>"])
            seen = 0
            for source, refusal in refusals:
                self.assertTrue(refusal.exits, source)
                for _, line in refusal.printed():
                    seen += 1
                    for one in typed:
                        self.assertNotIn(one, line, source)
                    whole = filled(line, {name: "FILLED" for name in ("project", "absolute-directory", "timestamp-directory",
                                                                      "version|staged-id", "dev|release", "inputs.json")})
                    self.parsed(source, whole)
                    for word in shlex.split(whole):          # what is hostile in it is this checkout's own path, whole
                        self.assertTrue("touch" not in word or self.HOSTILE in word, (source, line))
            self.assertGreater(seen, 150)
        # 3. The listing's own lines: the link that names a timestamp directory, and what removes a retired link.
        #    An installation under any other name gets a sentence and no command.
        self.parsed("instance_name.unnamed", filled(instance_name.unnamed("20261201T000000Z", hostile)[1], {"project": "p"}),
                    "ln", "20261201T000000Z", hostile + "/p")
        self.assertIsNone(instance_name.unnamed(self.HOSTILE, hostile)[1])
        self.assertIsNone(instance_name.unnamed("current", hostile)[1])
        removal = instance_name.removal(hostile + "/current")
        self.assertEqual(self.shell("bash", "-n", "-c", removal).returncode, 0, removal)
        search, _, rest = removal.partition("; [ $? -eq 1 ] && ")        # the one piece of shell in it, and it is fixed text
        for part in [search] + rest.split(" && "):
            self.parsed("instance_name.removal", part)
        self.assertEqual(shlex.split(rest), ["[", "-L", hostile + "/current", "]", "&&", "rm", "--", hostile + "/current"])
        self.assertEqual(shlex.split(removal)[-3:], ["rm", "--", hostile + "/current"])
        # 4. What a finished bootstrap prints, and the waiting line of a replaced run.
        for line in bootstrap.operating_instructions(places):
            if line.strip() and not line.startswith("\n"):
                self.parsed("bootstrap.operating_instructions", line.strip(), *[places[key] for key in (
                    "destination", "justfile", "command", "instance") if places[key] in shlex.split(line, comments=True)])
        self.assertEqual(sum(places[key] in shlex.split(line, comments=True) for line in bootstrap.operating_instructions(places)
                             for key in ("destination", "justfile", "command", "instance")), 2)       # 07R: start, status
        for line in bootstrap.operating_instructions(places, "release"):
            self.parsed("bootstrap.operating_instructions", line.strip(), places["command"], places["instance"])
        for line in bootstrap.commands(dict(places, job_store=hostile + "/jobs", control_store=hostile + "/control",
                                            configuration=hostile + "/c.json"), {"authority_uuid": "u $(touch $PWNED)"}).splitlines():
            self.parsed("bootstrap.commands", line)
            self.assertIn("$(touch $PWNED)", shlex.split(line)[1])
        source = (Path(replace_run.__file__)).read_text()
        self.assertIn('"waiting: restart the stack (`" + instance.lifecycle(places, "stop"', source)
        for channel in ("dev", "release"):                    # 07R: the one line, by channel
            for verb in ("start", "stop", "status"):
                self.parsed("instance.lifecycle", instance.lifecycle(places, verb, channel),
                            places["justfile"] if channel == "dev" else places["command"])
        # 5. THE DEPLOYED JUSTFILE, written into the hostile directory and RUN through `just`: its comments' two
        #    commands, and each recipe with a stand-in command that records its arguments.
        text = bootstrap.deployed_justfile(places)
        Path(places["justfile"]).parent.mkdir(parents=True)
        Path(places["justfile"]).write_text(text)
        commented = [line[1:].strip() for line in text.splitlines() if line.startswith("#     ")]
        self.assertEqual(len(commented), 2)
        self.parsed("deployed justfile comment", commented[0], places["destination"])
        self.parsed("deployed justfile comment", commented[1], places["justfile"])
        asked = self.top / "asked.log"
        Path(places["command"]).parent.mkdir(parents=True)
        Path(places["command"]).write_text("#!/bin/sh\nfor one in \"$@\"; do printf '%s\\n' \"$one\"; done >> "
                                           + shlex.quote(str(asked)) + "\n")
        os.chmod(places["command"], 0o755)
        interval = "5 $(touch $PWNED);`touch $PWNED`"
        for recipe, expected in ((("status",), ["status", "--instance", places["instance"]]),
                                 (("start",), ["instance", "start", "--instance", places["instance"]]),
                                 (("stop",), ["instance", "stop", "--instance", places["instance"]]),
                                 (("repository",), ["instance", "repository", "--instance", places["instance"]]),
                                 (("identity",), ["identity"]),
                                 (("monitor", interval), ["monitor", "--instance", places["instance"], "--interval", interval])):
            with self.subTest(recipe=recipe[0]):
                dry = self.shell(self.just_program, "--justfile", places["justfile"], "--dry-run", *recipe)
                self.assertEqual(dry.returncode, 0, dry.stderr)
                self.parsed("deployed justfile " + recipe[0], dry.stderr.strip(), places["command"], *expected)
                asked.unlink(missing_ok=True)
                for where, argv in (("/", [self.just_program, "--justfile", places["justfile"], *recipe]),
                                    (places["destination"], [self.just_program, *recipe])):
                    done = self.shell(*argv, cwd=where)
                    self.assertEqual(done.returncode, 0, (recipe, done.stderr))
                self.assertEqual(asked.read_text().split("\n")[:-1], expected * 2)
                self.assertFalse(self.pwned.exists(), "the deployed justfile executed part of a path or an argument")


class APrintedRecipeIsItsFixedForm(unittest.TestCase):
    """061 round 7 (owner 2026-12-17): "a refusal states what is wrong and prints the fixed command form with
    fill-in words". No retry is rebuilt from what the operator typed or from what was read from disk, so the
    words of every `just` line the release tools print are the module's own: a literal, or a word to fill in.
    The source is read, so a call added later with a variable in it fails here."""

    MAKERS = {"release.py": {"_just", "_form"}, "instance_name.py": {"form", "form_of"}, "instance.py": {"form"}, "bootstrap.py": {"form"},
              "manual_job.py": {"form"}, "pool_apply.py": {"form"}}

    def calls(self, name):
        import ast
        tree = ast.parse((Path(release.__file__).parent / name).read_text())
        for node in ast.walk(tree):
            called = node.func if isinstance(node, ast.Call) else None
            if isinstance(called, (ast.Name, ast.Attribute)) and (called.id if isinstance(called, ast.Name) else called.attr) in self.MAKERS[name]:
                yield ast, node

    def test_every_word_of_a_printed_recipe_is_a_literal_or_a_word_to_fill_in(self):
        seen = 0
        for name in self.MAKERS:
            for ast, node in self.calls(name):
                self.assertEqual(node.keywords if name == "release.py" else [], [], ast.unparse(node))
                # `form_of`'s third operand is the prose it is printed under, not a word of the command.
                for word in node.args[:2] if name == "instance_name.py" else node.args:
                    fill = isinstance(word, ast.Call) and isinstance(word.func, ast.Name) and word.func.id == "_fill"
                    literal = word.args[0] if fill and len(word.args) == 1 else word
                    passed = (isinstance(word, ast.Name) and word.id in ("recipe", "verb", "justfile") and name in ("release.py", "instance_name.py")
                              or isinstance(word, ast.Attribute) and ast.unparse(word) == "instance_name.INSTALLER_COMMAND")     # the table's own key
                    self.assertTrue(passed or (isinstance(literal, ast.Constant) and isinstance(literal.value, str)),
                                    "%s:%d: %s is not this module's own word" % (name, node.lineno, ast.unparse(node)))
                    if fill:
                        self.assertRegex(literal.value, r"^<[a-z|.-]+>\Z", ast.unparse(node))
                    seen += 1
        self.assertGreater(seen, 60)        # the scan found the calls: release.py alone prints over forty lines
        # ONE TABLE (round 8): no module spells the installer's command out for itself. What is left is the
        # one-operand repeat over an existing instance (`--inputs` alone), which is another command.
        for name in ("instance.py", "bootstrap.py", "manual_job.py", "pool_apply.py", "release.py", "instance_name.py"):
            text = (Path(release.__file__).parent / name).read_text()
            self.assertNotIn('"--project", "<project>"', text, name)
            if name != "instance_name.py":             # whose docstring describes the recipe's request in those words
                self.assertNotIn("--project <project>", text, name)

    def test_every_recipe_that_takes_a_project_has_its_form_in_the_table(self):
        """The table is walked, filled in and run by TheRecipesTakeAProject. Here: no recipe of v12/justfile that
        takes a project is missing from it, and the resolver's verbs are the table's."""
        from tools import instance_name
        text = (_DISTRIBUTION.parent / "justfile").read_text()
        taking = set(re.findall(r"^([a-z-]+) (?:INSTANCE|DESTINATION|INPUTS)\b", text, re.M))
        self.assertEqual(taking, {"deploy", "channel", "instance", "bootstrap", "start", "stop", "status", "monitor"})
        self.assertEqual(taking | {"releases", instance_name.INSTALLER_COMMAND}, set(instance_name.FORMS))
        self.assertEqual(set(instance_name.VERBS), taking - {"bootstrap"})


class TheDocumentedUpgradeStopsOnAFailedSnapshot(unittest.TestCase):
    """061 review r1: the upgrade block of STACK.md and RELEASING.md, PASTED into an ordinary shell.

    Round 8 (owner 2026-12-17, review r7 item 2 and C-a): THE NAME IS CHECKED FIRST, THEN THE SNAPSHOT, THEN THE
    DEPLOY. The block's first command is `just instance "$PROJECT"`, the check `just deploy` makes of the
    instances root and the project name, which prints the instance's real directory; a root or a name the
    deploy would refuse is refused there, and neither the snapshot nor the deploy runs. ONE ROOT FOR EVERY
    STEP: nothing in the block reads `BATON_INSTANCES_ROOT` but the two recipes, from the environment, so an
    exported value reaches both and a value that is set but not exported reaches neither.

    The `just` on PATH is a stand-in that records every call; it hands `instance` to the REAL recipe, so the
    check is the real one, and answers `deploy` itself. The snapshot is a stand-in installed command."""

    def setUp(self):
        self.top = Path(tempfile.mkdtemp(prefix="upgrade-block-"))
        self.addCleanup(shutil.rmtree, self.top, ignore_errors=True)
        self.asked = self.top / "asked.log"
        self.real = shutil.which("just")
        self.assertIsNotNone(self.real, "`just` is not on PATH; this case runs the `instance` recipe itself.")
        self.program(self.top / "bin" / "just", 0, 'if [ "$1" = instance ]; then exec ' + shlex.quote(self.real) + " --justfile "
                     + shlex.quote(str(_DISTRIBUTION.parent / "justfile")) + ' instance "$2"; fi\n')
        self.default = self.top / "home" / "baton-instances"

    def program(self, place, code, first=""):
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("#!/usr/bin/env bash\nprintf '%s\\n' \"$0 $* root=${BATON_INSTANCES_ROOT-}\" >> '" + str(self.asked) + "'\n" + first + "exit " + str(code) + "\n")
        place.chmod(0o755)

    def installed(self, at, code=0):
        """A stand-in installation at `at`/instance: its selector, and a command that records what it is asked."""
        self.program(at / "instance" / "distro" / release.COMMAND, code)
        (at / "instance" / instance.FILENAME).write_text("{}")
        return str(at / "instance")

    def blocks(self):
        for page in ("STACK.md", "RELEASING.md"):
            text = (_DISTRIBUTION.parent / "docs" / page).read_text()
            found = [block for block in re.findall(r"```sh\n(.*?)```", text, re.S) if 'just deploy "$PROJECT"' in block]
            self.assertEqual(len(found), 1, page)
            yield page, found[0]

    def pasted(self, block, **environ):
        """What was asked, in order, by `block` pasted into a shell: [(the program's name, the rest of the line)]."""
        self.asked.unlink(missing_ok=True)
        home = {"HOME": str(self.top / "home"), "PATH": str(self.top / "bin") + os.pathsep + os.environ["PATH"]}
        # On standard input and without `-e`: each line runs as it does at a prompt.
        self.done = subprocess.run(["bash"], input=block, text=True, capture_output=True, timeout=120, cwd=str(self.top), env={**home, **environ})
        return [(Path(line.split(" ", 1)[0]).name, line.split(" ", 1)[1]) for line in self.asked.read_text().splitlines()] if self.asked.exists() else []

    def version(self, block):
        # 07J: a living page names the version by its scheme, quoted ('12.<release>.<patch>'), as typed.
        return block.split("VERSION=")[1].split()[0].strip("'")

    def test_the_block_checks_the_name_then_snapshots_then_deploys(self):
        at = self.installed(self.default / "acme")
        for page, block in self.blocks():
            # The words of the block: the check is its first command, and nothing in it reads the root or a path.
            commands = [line for line in block.splitlines() if not line.startswith("PROJECT=")]
            self.assertEqual(commands[0], 'INSTANCE=$(just instance "$PROJECT") &&', page)
            self.assertEqual(commands[-1], 'just deploy "$PROJECT" "$VERSION"', page)
            for word in ("BATON_INSTANCES_ROOT", "realpath", "$HOME", "ROOT="):
                self.assertNotIn(word, block, page)
            asked = self.pasted(block)
            self.assertEqual(asked, [("just", "instance acme root="),
                                     (release.COMMAND, "snapshot --instance " + at + "/instance.json --output " + str(self.default / "acme" / "snapshots")
                                      + "/" + asked[1][1].rsplit("/", 1)[1]),
                                     ("just", "deploy acme " + self.version(block) + " root=")], page)
            self.assertRegex(asked[1][1], r"/snapshots/[0-9]{4}-[0-9]{2}-[0-9]{2}-pre-" + re.escape(self.version(block)) + r" root=\Z")

    def test_the_replay_and_verification_example_names_the_projects_snapshots(self):
        """06J: STACK.md's separate snapshot example, pasted with `$INSTANCE` as the upgrade block sets it. It used an
        undefined `$HOME_ROOT`, which made its `--output` and `--verify` `/snapshots/...`; each is
        `<project>/snapshots/<name>` now, the same directory the upgrade block snapshots into."""
        at = self.installed(self.default / "acme")
        text = (_DISTRIBUTION.parent / "docs" / "STACK.md").read_text()
        found = [block for block in re.findall(r"```sh\n(.*?)```", text, re.S) if "replay or verification" in block]
        self.assertEqual(len(found), 1)
        asked = self.pasted(found[0], INSTANCE=at)
        kept = str(self.default / "acme" / "snapshots" / "2026-12-13-pre-12.<release>.<patch>")       # 07J: no concrete version
        # 06J r2: one snapshot, named once; pasting the block does not also make an automatically named one.
        self.assertEqual(asked, [(release.COMMAND, "snapshot --instance " + at + "/instance.json --output " + kept + " root="),
                                 (release.COMMAND, "snapshot --instance " + at + "/instance.json --verify " + kept + " root=")])

    def test_a_failed_snapshot_or_an_absent_instance_stops_before_the_deploy(self):
        for page, block in self.blocks():
            # No such project: the check refuses, and nothing else is asked.
            self.assertEqual(self.pasted(block), [("just", "instance acme root=")], page)
            self.assertIn("refused: there is no instance named 'acme' under " + str(self.default), self.done.stderr, page)
            self.installed(self.default / "acme", 2)                  # a snapshot that fails
            self.assertEqual([name for name, _ in self.pasted(block)], ["just", release.COMMAND], page)
            shutil.rmtree(self.default)

    def test_a_root_or_a_name_the_deploy_would_refuse_is_refused_before_the_snapshot(self):
        """Review r7 (item 2, C-a): `<root>/current/..` and `PROJECT=current` reached the snapshot first, and the
        test expected it. THE CHECK IS FIRST NOW: each is refused by `just instance`, in the sentence the deploy
        refuses it in, and neither the snapshot nor the deploy is asked anything."""
        homes = self.top / "homes"
        self.installed(homes / "acme")
        self.installed(homes / "Odd_Name")
        os.symlink("acme", homes / "current")
        self.installed(self.top / "~" / "kept" / "acme")              # what a quoted `~/kept` would be, were it expanded or resolved
        named = "invalid project name 'current': `current` is the retired instance link's name"
        rows = ((str(homes) + "/current/..", "acme", "BATON_INSTANCES_ROOT=" + repr(str(homes) + "/current/..") + " names `current`, the retired instance link"),
                (str(homes), "current", named), (str(homes / "..") + "/homes", "current", named),
                (str(homes), "Odd_Name", "invalid project name 'Odd_Name': it does not start with a lowercase letter or a digit"),
                (str(homes), "acme/", "invalid project name 'acme/': it is a path"),
                (str(homes), "nobody", "there is no instance named 'nobody' under " + str(homes)),
                ("homes", "acme", "BATON_INSTANCES_ROOT='homes' is not an absolute path."),
                ("./homes/current/..", "acme", "BATON_INSTANCES_ROOT='./homes/current/..' is not an absolute path."),
                ("~/kept", "acme", "BATON_INSTANCES_ROOT='~/kept' is not an absolute path."))
        source = "just --justfile " + str(_DISTRIBUTION.parent / "justfile")
        for root, project, why in rows:
            for page, block in self.blocks():
                with self.subTest(page=page, root=root, project=project):
                    asked = self.pasted(block.replace("PROJECT=acme", "PROJECT=" + project), BATON_INSTANCES_ROOT=root)
                    self.assertEqual(asked, [("just", "instance " + project + " root=" + root)], "only the check ran")
                    self.assertIn("refused: " + why, self.done.stderr)
                    self.assertEqual(self.lines(self.done.stderr), ["export BATON_INSTANCES_ROOT=<absolute-directory>"] if "BATON_INSTANCES_ROOT=" in why
                                     else [source + " instance <project>", source + " releases"])
        # The same root with nothing wrong in it: all three steps, at its real path.
        for page, block in self.blocks():
            asked = self.pasted(block, BATON_INSTANCES_ROOT=str(homes) + "/")
            self.assertEqual([name for name, _ in asked], ["just", release.COMMAND, "just"], page)
            self.assertTrue(asked[1][1].startswith("snapshot --instance " + str(homes / "acme" / "instance" / instance.FILENAME) + " --output "
                                                   + str(homes / "acme" / "snapshots") + "/"), asked)

    def test_the_snapshot_and_the_deploy_read_one_instances_root(self):
        """Review r7 (C-a): with the root set but NOT exported, the block's own `${BATON_INSTANCES_ROOT:-...}` chose
        that directory for the snapshot and `just deploy` chose the default. Nothing in the block reads the
        variable now: the two recipes read the environment, so they read one value, exported or not."""
        default = self.installed(self.default / "acme")
        other = self.top / "elsewhere"
        real = self.installed(other / "20261201T000000Z")            # kept at a timestamp directory, named by its project link
        os.symlink("20261201T000000Z", other / "acme")
        for page, block in self.blocks():
            # Exported, as the guides say to set it: the check, the snapshot and the deploy are all of that root,
            # and the snapshot is named the real path the instance's records hold.
            for asked in (self.pasted(block, BATON_INSTANCES_ROOT=str(other)), self.pasted("export BATON_INSTANCES_ROOT=" + shlex.quote(str(other)) + "\n" + block)):
                self.assertEqual([name for name, _ in asked], ["just", release.COMMAND, "just"], page)
                self.assertTrue(asked[1][1].startswith("snapshot --instance " + real + "/instance.json --output " + str(other / "20261201T000000Z" / "snapshots") + "/"), asked)
                self.assertTrue(asked[0][1].endswith(" root=" + str(other)) and asked[2][1].endswith(" root=" + str(other)), asked)
            # Set but not exported: it reaches neither recipe, so both use the default, and so does the snapshot.
            asked = self.pasted("BATON_INSTANCES_ROOT=" + shlex.quote(str(other)) + "\n" + block)
            self.assertEqual([name for name, _ in asked], ["just", release.COMMAND, "just"], page)
            self.assertTrue(asked[1][1].startswith("snapshot --instance " + default + "/instance.json --output " + str(self.default / "acme" / "snapshots") + "/"), asked)
            self.assertTrue(asked[0][1].endswith(" root=") and asked[2][1].endswith(" root="), asked)
            # Both guides say how the root is set.
            self.assertIn("export BATON_INSTANCES_ROOT=/absolute/path", (_DISTRIBUTION.parent / "docs" / page).read_text(), page)

    def test_the_check_is_the_one_the_real_deploy_makes(self):
        """The block with the REAL `just` throughout, pasted in v12/ as the guides say, after a stand-in snapshot:
        what `just instance` refuses, the real `just deploy` refuses in the same sentence, so the check in front
        of the snapshot is the deploy's own and nothing is snapshotted that would not be deployed."""
        from tools import environment
        homes = self.top / "homes"
        self.installed(homes / "acme")
        os.symlink("acme", homes / "current")
        named = "invalid project name 'current': `current` is the retired instance link's name"
        for root, project, why in ((str(homes) + "/current/..", "acme", "BATON_INSTANCES_ROOT=" + repr(str(homes) + "/current/..") + " names `current`, the retired instance link"),
                                   (str(homes), "current", named)):
            env = {**os.environ, "BATON_INSTANCES_ROOT": root, "BATON_RELEASE_ROOT": str(self.top / "opt"), environment.VENV_ENV: str(environment.venv_path())}
            for page, block in self.blocks():
                self.asked.unlink(missing_ok=True)
                done = subprocess.run(["bash"], input=block.replace("PROJECT=acme", "PROJECT=" + project), text=True, capture_output=True, timeout=120,
                                      cwd=str(_DISTRIBUTION.parent), env=env)
                self.assertIn("refused: " + why, done.stderr, (page, root, project))
                self.assertFalse(self.asked.exists(), "the snapshot ran before the check")
            deploy = subprocess.run([self.real, "deploy", project, "12.9.9"], text=True, capture_output=True, timeout=120, cwd=str(_DISTRIBUTION.parent), env=env)
            self.assertEqual(deploy.returncode, 2, deploy.stderr)
            self.assertIn("refused: " + why, deploy.stderr)
            self.assertEqual(done.stderr.split(". Nothing")[0], deploy.stderr.split(". Nothing")[0], "one check, one sentence")
        self.assertEqual((homes / "acme" / "instance" / instance.FILENAME).read_text(), "{}")

    def lines(self, said):
        return [line.strip() for line in said.splitlines() if line.startswith("    ")]


class ADeployRefusesBeforeStopping(DeployFixture):
    def test_a_staged_build_on_a_release_instance_names_just_release(self):
        place = self.instance(channel="release")
        said = self.refused(place, self.staged.name)
        self.assertIn("with main at " + self.commit + ", " + self.just("release"), said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_a_damaged_archive_is_refused_by_its_checksum(self):
        place = self.instance()
        archive = self.released / ("baton-" + VERSION + "-linux-x86_64.tar.gz")
        os.chmod(self.released, 0o755)
        os.chmod(archive, 0o644)
        archive.write_bytes(archive.read_bytes() + b"\0")
        said = self.refused(place, VERSION)
        self.assertIn("SHA256SUMS", said)
        self.assertIn(self.just("release"), said)

    def test_a_changed_staged_runtime_is_refused(self):
        place = self.instance()
        (self.staged / "distro" / "_internal" / "lib.so").write_text("tampered")
        said = self.refused(place, self.staged.name)
        self.assertIn("Rebuild commit " + self.commit + " with `" + self.just("build", "<sha>") + "`.", said)

    def test_executing_work_is_refused_naming_the_drain(self):
        place = self.instance()
        self.run.status = {"canonical": True, "jobs": [{"job_id": "job-a", "stages": [
            {"stage_id": "job-a/implementation", "state": "running", "runtime": {"execution_runtime": "running"}}]}]}
        said = self.refused(place, VERSION)
        self.assertIn("job-a/implementation is running", said)
        self.assertIn("manager drain-admissions --instance " + str(place), said)
        # 035: the rc.1 runtime still takes its former retry operand.
        self.assertIn(" --operation-id deploy-", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_an_unreadable_status_is_refused(self):
        place = self.instance()
        self.run.fail["status"] = "the store is locked"
        said = self.refused(place, VERSION)
        self.assertIn("status --instance", said)

    def test_a_version_older_than_the_stores_is_refused_naming_the_converter(self):
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, job_store=20))
        said = self.refused(place, VERSION)
        self.assertIn("job_store is at schema 20", said)
        self.assertIn("tools.job_store_conversion", said)
        self.assertIn(self.just("build", "<sha>") + " && " + self.just("deploy"), said)

    def test_stores_needing_a_forward_conversion_are_not_deployed_in_place_and_no_dead_command_is_printed(self):
        """061 review r3, owner ruling 2026-12-17: this refusal printed the new runtime's `upgrade`, which could
        not reach its own snapshot. No upgrade in place crosses a store conversion: the refusal says so, names
        the path the owner ruled (job export, job load; Job 06C) and the listing that marks the
        versions that do deploy, by a line that runs from the repository root."""
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, authority_store=9))
        said = self.refused(place, VERSION)
        self.assertIn("tools.authority_conversion", said)
        self.assertNotIn("upgrade --instance", said)
        self.assertNotIn("<dir>/distro", said)
        self.assertIn("no upgrade in place crosses one (owner ruling 2026-12-17). Nothing was stopped or changed.", said)
        self.assertIn("`job export` and `job load` (INSTALL.md, \"Move to a later release\")", said)
        self.assertTrue(said.endswith("Those are marked deployable in: " + self.just("releases")), said)

    def test_a_runtime_older_than_job_015_is_refused_for_a_schema_11_authority(self):
        # Owner ruling 2026-12-15 (b): rolling back to a runtime that serves
        # Authority 10 would nominate revision-1 text; it is refused, naming
        # a deploy that serves the store.
        place = self.instance(schemas=dict(release_fixture.SCHEMAS, authority_store=11))
        said = self.refused(place, VERSION)
        self.assertIn("authority_store is at schema 11", said)
        self.assertIn("in-place upgrade-runtime step", said)
        self.assertIn("no converter goes back", said)
        self.assertIn(self.just("build", "<sha>") + " && " + self.just("deploy"), said)

    def test_authority_10_to_11_needs_no_separate_conversion(self):
        # Forward, `upgrade-runtime` steps it in place, so deploy proceeds.
        serves = dict(release_fixture.SCHEMAS, authority_store=11)
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS), serves), ("ok", ""))
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS, authority_store=9), serves)[0], "converts")
        self.assertEqual(release.compatibility(dict(release_fixture.SCHEMAS, authority_store=11), release_fixture.SCHEMAS)[0], "too-old")

    def test_an_unknown_target_names_just_releases(self):
        place = self.instance()
        self.assertIn("list what exists with: " + self.just("releases"), self.refused(place, "12.9.9"))

    def test_an_unknown_instance_names_just_releases(self):
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy("nowhere", VERSION)
        self.assertIn("there is no instance named 'nowhere' under " + str(self.homes), str(refused.exception))
        self.assertEqual([line.strip() for line in str(refused.exception).splitlines() if line.startswith("    ")],
                         [self.just("deploy", "<project>", "<version|staged-id>"), self.just("releases")])


class AFailedStepNamesTheWayOn(DeployFixture):
    def test_a_failed_start_leaves_the_new_runtime_and_names_both_ways_on(self):
        place = self.instance()
        self.run.fail["start"] = "port in use"
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        said = str(refused.exception)
        self.assertIn("start failed (port in use)", said)
        self.assertIn(self.just("start", "<project>"), said)
        self.assertIn("rerun " + self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_a_failed_upgrade_restarts_the_installed_runtime(self):
        place = self.instance()
        before = instance.read(place)["runtime"]
        self.run.fail["upgrade-runtime"] = "store busy"
        self.run.calls.clear()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        self.assertEqual(self.verbs(), ["status", "identity", "stop", "upgrade-runtime", "start"])
        # The restart addresses the runtime still installed, in its own spelling.
        self.assertEqual(self.run.spoken[-1], ("start", False))
        self.assertEqual(self.run.calls[-1][1], "start")
        self.assertIn("the installed runtime was started again", str(refused.exception))
        self.assertEqual(instance.read(place)["runtime"], before)
        # 04X: it names the step to run by hand, not "fix the cause".
        self.assertNotIn("fix the cause", str(refused.exception))
        self.assertIn("instance upgrade-runtime --instance " + str(place), str(refused.exception))
        self.assertIn(self.just("start", "<project>"), str(refused.exception))

    def test_an_identity_that_disagrees_with_the_manifest_is_refused_naming_a_rollback(self):
        place = self.instance()
        original = self.run

        def lying(argv, **kw):
            done = original(argv, **kw)
            if argv[-1] == "identity":
                said = json.loads(done.stdout)
                said["release"] = "dev build"
                done.stdout = json.dumps(said)
            return done
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.deploy(place.parent.parent.name, VERSION, base=self.base, stream=self.stream, run=lying, environ=self.environ)
        self.assertIn("roll back by deploying the previous version: " + self.just("deploy", "<project>", "<version|staged-id>"), str(refused.exception))


class AnInterruptedUpgradeIsFinishedByTheRerun(DeployFixture):
    """01L S6d (review of S6e): a deploy that fails between the runtime swap and
    the selector's republication leaves the stack stopped, the intent behind
    and a selector `status` refuses. The rerun it names resumes that upgrade
    instead of stopping at the status read."""

    def interrupted(self, place):
        from unittest import mock
        from tools import runtime_upgrade
        real = instance.publish
        calls = []

        def publish(where, document):
            calls.append(str(where))
            if str(where) == str(place):
                raise OSError("injected: the selector write failed after the swap")
            return real(where, document)
        with mock.patch.object(runtime_upgrade.instance, "publish", publish), \
                self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, VERSION)
        intent = place.parent / runtime_upgrade.INTENT
        self.assertTrue(intent.exists())
        # Swapped, not published: the installed command now refuses its selector.
        self.assertNotEqual(instance.read(place)["runtime"]["digest"],
                            instance.manifest(place.parent / "distro")["digest"])
        return str(refused.exception), intent

    def test_the_rerun_resumes_the_recorded_upgrade_and_starts_the_new_runtime(self):
        place = self.instance()
        said, intent = self.interrupted(place)
        self.assertIn("restarting the installed runtime also failed", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>") + " resumes a recorded upgrade", said)
        self.run.calls.clear()
        self.run.spoken.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # No status read and no stop: the stack is stopped and the selector
        # cannot be verified until the recorded upgrade publishes it.
        self.assertEqual(self.verbs(), ["identity", "upgrade-runtime", "start", "identity"])
        self.assertIn("resuming the runtime upgrade recorded at " + str(intent), self.stream.getvalue())
        self.assertFalse(intent.exists())
        manifest = json.loads((self.released / "MANIFEST.json").read_text())
        self.assertEqual(instance.read(place)["runtime"]["digest"], manifest["runtime"]["digest"])
        self.assertEqual(self.run.spoken[-2:], [("start", True), ("identity", True)])

    def test_another_target_is_refused_naming_the_command_that_finishes_it(self):
        place = self.instance()
        _, intent = self.interrupted(place)
        self.run.calls.clear()
        with self.assertRaises(release.ReleaseRefusal) as refused:
            self.deploy(place, self.staged.name)
        said = str(refused.exception)
        self.assertIn(str(intent) + " records an interrupted runtime upgrade", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place) + " --distro '<distro>'", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)
        self.assertEqual(self.run.calls, [])
        self.assertTrue(intent.exists())


class AnUnreadableIntentIsRefusedNamingTheFix(DeployFixture):
    def test_a_non_object_or_torn_intent_refuses_without_a_traceback(self):
        from tools import runtime_upgrade
        for text in ("[1, 2]", "{\"to\": {\"runtime\": {}}}", "{torn", "{\"to\": {\"runtime\": {\"digest\": 7}}}"):
            with self.subTest(text=text):
                place = self.instance(name="t" + str(abs(hash(text)) % 10 ** 6))      # 061 N1: a project name
                intent = place.parent / runtime_upgrade.INTENT
                intent.write_text(text)
                said = self.refused(place, VERSION)
                self.assertIn(str(intent) + " is not a runtime upgrade intent this deploy can read", said)
                self.assertIn("instance upgrade-runtime --instance " + str(place), said)
                self.assertIn("mv " + str(intent) + " " + str(intent) + ".unreadable", said)
                self.assertIn("rerun " + self.just("deploy", "<project>", "<version|staged-id>"), said)
                self.assertEqual(intent.read_text(), text)


class EachRuntimeInItsOwnSpelling(DeployFixture):
    """01L S6e, owner RULINGS 2026-12-15: `just deploy` addresses the runtime
    it stops and the one it installs each in the spelling that runtime serves,
    detected from the runtime's identity (never by trying one and reading a
    refusal), and rewrites the deployed justfile for the runtime installed."""

    def test_an_rc1_shaped_instance_deploys_to_the_new_runtime_and_its_justfile_follows(self):
        from tools import bootstrap
        place = self.instance()
        places = instance.layout(str(place.parent))
        old = bootstrap.deployed_justfile(places, instance.read(place)["identity"])
        Path(places["justfile"]).write_text(old)
        self.assertIn('{{quote(COMMAND)}} start --instance', old)      # 061 N2: each operand through quote()
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        lifecycle = [c[1:3] for c in self.run.calls if c[0] != "git" and "identity" not in c and "status" not in c]
        self.assertEqual(lifecycle, [["stop", "--instance"], ["instance", "upgrade-runtime"], ["instance", "start"]])
        self.assertEqual([one for one in self.run.spoken if one[0] in ("stop", "upgrade-runtime", "start")],
                         [("stop", False), ("upgrade-runtime", True), ("start", True)])
        text = Path(places["justfile"]).read_text()
        self.assertEqual(text, bootstrap.deployed_justfile(places))
        for verb in ("start", "stop", "repository"):
            self.assertIn('{{quote(COMMAND)}} instance ' + verb + ' --instance', text)
        self.assertEqual(instance.read(place)["identity"]["cli_spelling"], 2)
        # A second deploy of a newer runtime stops it in the new spelling too.
        self.run.calls.clear()
        self.run.spoken.clear()
        self.assertEqual(self.deploy(place, self.staged.name), 0)
        self.assertEqual([one for one in self.run.spoken if one[0] in ("stop", "upgrade-runtime", "start")],
                         [("stop", True), ("upgrade-runtime", True), ("start", True)])

    def test_the_drain_named_for_executing_work_is_the_installed_runtime_s(self):
        place = self.instance()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.run.calls.clear()
        self.run.status = {"canonical": True, "jobs": [{"job_id": "job-a", "stages": [
            {"stage_id": "job-a/implementation", "state": "running", "runtime": {"execution_runtime": "running"}}]}]}
        said = self.refused(place, self.staged.name)
        self.assertIn("scheduler drain --instance " + str(place), said)
        self.assertNotIn("manager drain-admissions", said)
        # 035: this fixture's installed runtime reports `cli_spelling` 2: the
        # S6 nouns with the former operand; spelling 3 takes `--request-id`.
        self.assertIn(" --operation-id deploy-", said)
        self.assertNotIn("--request-id", said)


class AnAdapterChangeDeploysTheReleaseImages(DeployFixture):
    """Job 04X, field incident 2026-12-15: release 38 reworded the worker
    instructions every adapter embeds, so the new runtime refused the stored
    adapters inside upgrade-runtime, after the stop. Deploy now asks the
    target's own provider policy (the probe that qualifies an image, run over
    the release's worker-context) before anything stops; on a change the
    target runtime builds its worker images (`pool install-images`, docker
    answered by the fixture) and upgrade-runtime gets the complete plan."""

    PIN = {"codex": "sha256:" + "1" * 64, "claude": "sha256:" + "2" * 64}
    BUILT = {"codex": "sha256:" + "c" * 64, "claude": "sha256:" + "d" * 64}

    def setUp(self):
        super().setUp()
        # The images the fixture "builds" do not exist; each one's qualification
        # (installed tree, CLI build, in-image adapter probe) is the real
        # `adapter_policy_upgrade.qualify` in the test that refuses on it, and a
        # labelled recorder here, keeping the row it was given.
        from unittest import mock
        from tools import adapter_policy_upgrade
        self.qualified = []
        self.real_qualify = adapter_policy_upgrade.qualify
        patcher = mock.patch.object(adapter_policy_upgrade, "qualify", side_effect=lambda worker, source, build: (
            self.qualified.append((worker["worker_id"], worker["deployment"]["image_digest"],
                                   worker["deployment"]["adapter_digest"], source, build))
            or self.prestop.append(worker) or {}))
        self.prestop = []
        patcher.start()
        self.addCleanup(patcher.stop)

    def workers(self, place, *, changed):
        from baton_v12 import provider_policy
        from tools import worker_image_install
        source = Path(release_fixture.__file__).resolve().parents[3]
        rows = []
        for provider, model, role in (("codex", "gpt-6-astra", "review"), ("claude", "claude-fable-5", "implementation")):
            build = worker_image_install.cli_build((source / "worker" / ("Dockerfile." + provider)).read_text())
            selection = dict(provider=provider, requested_model=model, reported_identity=model, cli_build=build)
            adapter = provider_policy.digest(provider_policy.adapter(selection, network="baton-net", design=False))
            rows.append({"worker_id": provider + "-worker", "role": role, "deployment": {
                "network": "baton-net", "image_digest": self.PIN[provider],
                "adapter_digest": "sha256:" + "0" * 64 if changed == provider or changed is True else adapter,
                "profile_name": provider + "-profile", "profile_digest": "sha256:" + "3" * 64,
                "input_manifest": {"worker_image_digest": self.PIN[provider], "manifest_digest": "sha256:" + "4" * 64},
                "provider_contract": {"selection": selection, "adapter": {"provider": provider},
                                      "runtime_profile": {"name": provider + "-profile", "provider": provider,
                                                          "image_reference": self.PIN[provider],
                                                          "image_digest": self.PIN[provider], "cli_build": build}}}})
        # A worker without a provider contract is not part of the plan.
        rows.append({"worker_id": "verifier", "role": "verification", "deployment": {"network": "baton-net"}})
        self.run.image_providers[self.PIN["codex"]] = "codex"
        Path(instance.read(place)["deployment"]).write_text(json.dumps({"workers": rows}))
        return rows

    def kinds(self):
        def kind(call):
            if call[0] == sys.executable:
                return "probe"
            if call[0] == "docker":
                return "docker"
            if "install-images" in call:
                return "install-images"
            return next(a for a in call[1:] if not a.startswith("-") and not a.startswith("/")
                        and a not in ("instance", "scheduler"))
        return [kind(c) for c in self.run.calls if c[0] != "git"]

    def test_an_instructions_change_deploys_in_one_command_with_the_plan_passed(self):
        place = self.instance()
        rows = self.workers(place, changed="claude")
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # Asked and built before the stop; one plan for every provider worker.
        self.assertEqual(self.kinds(), ["status", "identity", "probe", "probe", "install-images", "docker", "docker",
                                        "stop", "upgrade-runtime", "start", "identity"])
        upgrade = [c for c in self.run.calls if "upgrade-runtime" in c][0]
        self.assertIn("--worker-images", upgrade)
        (plan,) = self.run.plans
        self.assertTrue(plan["source"].endswith("/" + release.WORKER_CONTEXT), plan["source"])
        self.assertEqual(plan["workers"], [
            {"worker": row["worker_id"], "from_image": self.PIN[p], "image": self.BUILT[p],
             "cli_build": row["deployment"]["provider_contract"]["selection"]["cli_build"]}
            for row, p in zip(rows, ("codex", "claude"))])
        install = [c for c in self.run.calls if "install-images" in c][0]
        self.assertEqual(install[0], upgrade[0])
        # Every planned image was qualified before the stop, against the
        # adapter the target realizes for that worker.
        from baton_v12 import provider_policy
        self.assertEqual([q[:2] + q[3:] for q in self.qualified], [
            (row["worker"], row["image"], plan["source"], row["cli_build"]) for row in plan["workers"]])
        for (worker, _, adapter, _, _), row in zip(self.qualified, rows):
            selection = row["deployment"]["provider_contract"]["selection"]
            self.assertEqual(adapter, provider_policy.digest(provider_policy.adapter(
                selection, network="baton-net", design=False)), worker)
        # The worker qualified before the stop is the one `prepare` composes
        # after it (`_replace_worker`: the deployment updated by `replacement`).
        from copy import deepcopy
        from tools import worker_image_upgrade
        for checked, row in zip(self.prestop, plan["workers"]):
            original = next(w for w in rows if w["worker_id"] == row["worker"])
            after = deepcopy(original)
            after["deployment"].update(worker_image_upgrade.replacement(original, row["image"], row["cli_build"]))
            self.assertEqual(checked, after)
            self.assertNotEqual(checked["deployment"]["profile_name"], original["deployment"]["profile_name"])
        self.assertTrue(install[install.index("--state") + 1].startswith(str(self.base / "worker-images") + "/"))
        self.assertIn("adapters change under " + VERSION + " for claude-worker", self.stream.getvalue())
        self.assertIn("upgraded   all selected worker policies and images", self.stream.getvalue())
        self.assertEqual(instance.read(place)["identity"]["release"], VERSION)
        # The image record is kept for the next deploy of the same release: no rebuild.
        place2 = self.instance(name="acme-two")
        self.workers(place2, changed=True)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place2, VERSION), 0)
        self.assertNotIn("docker", self.kinds())
        self.assertEqual(len(self.run.plans), 2)

    def test_an_unchanged_adapter_adds_no_image_step(self):
        place = self.instance()
        self.workers(place, changed=None)
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.assertEqual(self.kinds(), ["status", "identity", "probe", "probe", "stop", "upgrade-runtime", "start",
                                        "identity"])
        self.assertNotIn("--worker-images", [c for c in self.run.calls if "upgrade-runtime" in c][0])
        self.assertEqual(self.run.plans, [])
        self.assertIn("adapters unchanged for every worker under " + VERSION + "; every worker image carries its "
                      "worker code", self.stream.getvalue())
        # 0AD: what each image carries was read and compared, by deploy before the stop and by upgrade-runtime.
        self.assertEqual(self.run.images_read, [self.PIN["codex"], self.PIN["claude"]] * 2)

    def test_0AD_a_stale_worker_image_deploys_the_release_images_with_every_adapter_unchanged(self):
        """0AD (field defect 2026-12-24): a release changed worker code its images COPY with every adapter
        unchanged, and deploy printed "adapters unchanged" and kept the previous release's images. A worker image whose Baton
        files are not the target's worker-context now moves every provider worker to the release's images, as a
        changed adapter does: built, qualified and passed to upgrade-runtime before anything stops."""
        place = self.instance()
        rows = self.workers(place, changed=None)
        self.run.stale_images.add(self.PIN["claude"])
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        self.assertEqual(self.kinds(), ["status", "identity", "probe", "probe", "install-images", "docker", "docker",
                                        "stop", "upgrade-runtime", "start", "identity"])
        said = self.stream.getvalue()
        self.assertIn("stale worker images under " + VERSION + ": claude-worker (image " + self.PIN["claude"]
                      + ": claude_agent.py differs from worker/claude_agent.py)", said)
        self.assertIn("building " + VERSION + "'s worker images for claude-worker; every provider worker (codex-worker, "
                      "claude-worker) moves to them, a worker on a team image too", said)
        self.assertNotIn("adapters change", said)
        (plan,) = self.run.plans
        self.assertEqual(plan["workers"], [
            {"worker": row["worker_id"], "from_image": self.PIN[p], "image": self.BUILT[p],
             "cli_build": row["deployment"]["provider_contract"]["selection"]["cli_build"]}
            for row, p in zip(rows, ("codex", "claude"))])
        self.assertIn("upgraded   all selected worker policies and images", said)

    def test_0AD_an_upgrade_runtime_without_replacement_images_refuses_a_stale_image(self):
        # By hand, `instance upgrade-runtime` with no --worker-images over a stale image: refused before any
        # change, naming the steps that replace it in that upgrade (this fixture runs the real upgrade).
        place = self.instance()
        self.workers(place, changed=None)
        distro = self.staged / "distro"
        self.run.stale_images.add(self.PIN["claude"])
        done = self.run([str(distro / release.COMMAND), "instance", "upgrade-runtime", "--instance", str(place),
                         "--distro", str(distro)])
        self.assertEqual(done.returncode, 1, done.stdout)
        said = done.stderr
        self.assertIn("stale worker images: claude-worker (image " + self.PIN["claude"] + ": claude_agent.py differs "
                      "from worker/claude_agent.py)", said)
        self.assertIn("nothing was changed", said)
        # Review r1: the steps travel as exits, each command whole on its own line (never cut with the prose).
        lines = said.splitlines()
        self.assertIn(": " + str(distro / release.COMMAND) + " pool install-images --request-id '<new-uuid>' --state "
                      "'<new state directory>' --context '<release>/worker-context'", lines[2])
        self.assertTrue(lines[3].startswith("Team image: a team image (a toolchain layer on a release image) is "
                                            "rebuilt on that reference"), lines[3])
        self.assertTrue(lines[4].startswith("Plan: write <plan.json>"), lines[4])
        self.assertIn('"cli_build": "<its CLI build>", "from_image": "' + self.PIN["claude"]
                      + '", "image": "<new image ID>"', lines[5])
        self.assertIn('"from_image": "' + self.PIN["codex"] + '", "image": "' + self.PIN["codex"] + '"', lines[5])
        self.assertIn("first replace <new-uuid> and <new state directory> and <release>/worker-context:", lines[2])
        self.assertTrue(lines[7].endswith(": " + str(distro / release.COMMAND) + " instance upgrade-runtime --instance "
                                          + str(place) + " --distro " + str(distro) + " --worker-images '<plan.json>'"),
                        lines[7])
        self.assertEqual(instance.read(place)["runtime"]["digest"], instance.manifest(place.parent / "distro")["digest"])
        self.assertFalse((place.parent / "runtime-upgrade.json").exists())

    def test_0AD_a_worker_image_that_cannot_be_read_is_refused_before_stopping(self):
        place = self.instance()
        self.workers(place, changed=None)
        self.run.unreadable_images.add(self.PIN["claude"])
        said = self.refused(place, VERSION)
        self.assertIn("a worker image cannot be read to compare its worker code with " + VERSION, said)
        self.assertIn("No such image: " + self.PIN["claude"], said)
        self.assertIn("nothing was stopped", said)
        self.assertIn("pool upgrade-image", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_a_failed_image_build_is_refused_before_stopping_naming_the_commands(self):
        place = self.instance()
        self.workers(place, changed=True)
        self.run.fail["install-images"] = "docker: cannot reach the daemon"
        said = self.refused(place, VERSION)
        self.assertIn("cannot reach the daemon", said)
        self.assertIn("nothing was stopped", said)
        self.assertIn("pool install-images --request-id <new-uuid> --state " + str(self.base / "worker-images"), said)
        self.assertIn('"from_image": "' + self.PIN["codex"] + '"', said)
        self.assertIn("<dir>/distro/baton-v12-stack pool install-images", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place), said)
        self.assertIn("--worker-images <plan.json>", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_an_image_that_fails_qualification_is_refused_before_stopping(self):
        # The REAL qualification: the record replays an image the engine no
        # longer has (pruned since), which `docker image inspect` reports.
        from unittest import mock
        from tools import adapter_policy_upgrade, installed_worker
        place = self.instance()
        self.workers(place, changed=True)
        asked = []

        def engine(docker, *arguments):
            asked.append(arguments[:3])
            raise installed_worker.Unreadable("docker image inspect exited 1: Error: No such image: " + arguments[-1])
        with mock.patch.object(adapter_policy_upgrade, "qualify", self.real_qualify), \
                mock.patch.object(installed_worker, "_docker", side_effect=engine):
            said = self.refused(place, VERSION)
        self.assertEqual(asked, [("image", "inspect", self.BUILT["codex"])])
        self.assertIn("No such image: " + self.BUILT["codex"], said)
        self.assertIn("codex-worker", said)
        self.assertIn("nothing was stopped", said)
        self.assertIn("pool install-images --request-id <new-uuid>", said)
        self.assertIn("instance upgrade-runtime --instance " + str(place), said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)
        self.assertEqual(self.run.plans, [])

    def test_a_build_without_worker_context_is_refused_naming_the_commands(self):
        # A staged build of a commit from before 04T: runtime only, no context.
        release_fixture.git(self.repository, "rm", "--quiet", release.CONTEXT_WRITER)
        release_fixture.git(self.repository, "commit", "--quiet", "-m", "before 04T")
        self.commit = release_fixture.git(self.repository, "rev-parse", "HEAD")
        staged = self.build(self.commit, images=False)
        self.assertFalse((staged / release.WORKER_CONTEXT).exists())
        place = self.instance()
        self.workers(place, changed=None)
        said = self.refused(place, staged.name)
        self.assertIn("carries no worker-context", said)
        self.assertIn("docker build -f worker/Dockerfile.codex", said)
        self.assertIn('"source": "<that checkout>/v12"', said)
        self.assertIn("instance upgrade-runtime --instance " + str(place) + " --distro " + str(staged / "distro")
                      + " --worker-images <plan.json>", said)
        self.assertIn(self.just("start", "<project>"), said)
        # An instance without provider workers has nothing to compare and deploys it.
        bare = self.instance(name="bare")
        self.assertEqual(self.deploy(bare, staged.name), 0)

    def test_a_selection_the_target_cannot_realize_is_refused_before_stopping(self):
        place = self.instance()
        self.workers(place, changed=True)
        self.run.fail["probe"] = "PolicyRefusal: selected provider has no supported policy realization"
        said = self.refused(place, VERSION)
        self.assertIn("no supported policy realization", said)
        self.assertIn("pool upgrade-image", said)
        self.assertIn(self.just("deploy", "<project>", "<version|staged-id>"), said)

    def test_a_resumed_worker_image_upgrade_still_resumes_with_its_recorded_plan(self):
        from unittest import mock
        from tools import runtime_upgrade
        place = self.instance()
        self.workers(place, changed=True)
        real = instance.publish

        def publish(where, document):
            if str(where) == str(place):
                raise OSError("injected: the selector write failed after the swap")
            return real(where, document)
        with mock.patch.object(runtime_upgrade.instance, "publish", publish), \
                self.assertRaises(release.ReleaseRefusal):
            self.deploy(place, VERSION)
        intent = place.parent / runtime_upgrade.INTENT
        recorded = json.loads(intent.read_text())["workers"]["request"]
        self.run.calls.clear()
        self.assertEqual(self.deploy(place, VERSION), 0)
        # No status, stop, probe or image build: the recorded selection is passed as it was.
        self.assertEqual(self.kinds(), ["identity", "upgrade-runtime", "start", "identity"])
        self.assertEqual(self.run.plans[-1], recorded)
        self.assertFalse(intent.exists())
        self.assertIn("resuming   the recorded upgrade", self.stream.getvalue())


class TheChannel(DeployFixture):
    def test_a_selector_without_a_channel_reads_as_dev_and_is_not_rewritten(self):
        place = self.instance()
        before = place.read_bytes()
        self.assertNotIn("channel", json.loads(before))
        self.assertEqual(instance.channel(instance.read(place)), "dev")
        self.assertEqual(place.read_bytes(), before)

    def test_channel_records_a_choice_and_a_bad_one_is_refused(self):
        place = self.instance()
        self.assertEqual(release.set_channel("acme", "release", stream=self.stream, environ=self.environ), 0)
        self.assertEqual(instance.read(place)["channel"], "release")
        with self.assertRaises(release.ReleaseRefusal) as refused:
            release.set_channel("acme", "beta", stream=self.stream, environ=self.environ)
        self.assertIn("use one of dev, release: " + self.just("channel", "<project>", "<dev|release>"), str(refused.exception))
        # A STORED channel that is none (review r7): the recipe that records one reads this file first and is
        # refused by it, so no command is named. The file is, with what to set in it.
        document = dict(instance.read(place), channel="beta")
        said = instance.malformed(document, place)
        self.assertEqual(said, str(place) + " names channel 'beta'; a channel is one of dev, release. No command reads this file until it names one, "
                         "the command that records a channel included: edit " + str(place) + " and set \"channel\" to one of them")
        instance.publish(place, document)
        with self.assertRaises(instance.InstanceRefusal) as refused:
            release.set_channel("acme", "dev", stream=self.stream, environ=self.environ)
        self.assertIn(said, str(refused.exception))
        self.assertNotIn("just ", str(refused.exception))
        fixed = json.loads(place.read_text())
        fixed["channel"] = "dev"                       # what the sentence says to do
        place.write_text(json.dumps(fixed))
        self.assertEqual(release.set_channel("acme", "release", stream=self.stream, environ=self.environ), 0)
        self.assertEqual(instance.read(place)["channel"], "release")

    def test_emit_records_the_channel_bootstrap_was_given(self):
        self.assertEqual(instance.emit("/srv/x", authority_uuid="a", identity={}, runtime={"files": 1, "digest": "d"},
                                       channel="release")["channel"], "release")
        self.assertEqual(instance.emit("/srv/x", authority_uuid="a", identity={},
                                       runtime={"files": 1, "digest": "d"})["channel"], "dev")

    def test_the_command_line_refuses_with_exit_two(self):
        place = self.instance(channel="release")
        stream = io.StringIO()
        code = release.main(["--root", str(self.base), "deploy", place.parent.parent.name, self.staged.name], stream=stream,
                            run=self.run, environ=self.environ)
        self.assertEqual(code, 2)
        self.assertEqual(release.main(["--root", str(self.base), "deploy", str(place), VERSION], stream=stream, run=self.run,
                                      environ=self.environ), 2)                 # a path is not a name
        self.assertNotIn("stop", self.verbs())


if __name__ == "__main__":                                  # pragma: no cover
    unittest.main()
