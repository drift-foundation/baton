"""Job 061: which installed instance an operator named.

ONE RULE (rule B, owner 2026-12-17) for every source recipe that takes an
instance: `deploy`, `channel`, `start`, `stop`, `status`, `monitor`, the
PROJECT of `bootstrap`, the refusal `promote` answers with, and the listing
(`releases`).

A RECIPE TAKES A PROJECT NAME AND NOTHING ELSE. A project name is
`[a-z0-9][a-z0-9._-]{0,62}`, matched whole, and is not `current`. There is no
path selector: a word with a `/` in it, `..`, a leading dot or dash, an upper
case letter, a trailing line break or anything else that is not a project name
is refused as it stands, in one sentence: `invalid project name '<word>': <why>
(a project name is one directory name matching [a-z0-9][a-z0-9._-]{0,62}, not
'current')`. Nothing about such a word is tidied, resolved, looked up or
renamed, so there is nothing in it to follow (owner 2026-12-17: "we don't need
rename feature, we can just say 'invalid name and explain why'").

THE INSTANCE IS `<instances root>/<project>/instance`, and `<project>` there is
one of two things:

    a real directory    where a fresh `bootstrap` installs;
    a name link         a link whose target is exactly the name of a real
                        directory directly under the instances root that holds
                        an installation: a project directory or a timestamp
                        directory. Two uses (08D, finding D51):
                        the TEAM NAME (`bootstrap --team <name>`), the one stable
                        name of a team's live instance, which `job load` on a
                        later release's fresh instance moves to it in one step
                        (`name_instance`); and the LEGACY LINK
                        (`ln -s -- 20261206T232154Z <instances root>/<project>`):
                        an installation made under the retired timestamp
                        convention keeps that real path, because its records
                        hold absolute paths, and this link is its name. A link
                        an operator made by hand to such a directory is read
                        the same way.

A link with any other target is refused, and so is a `<project>/instance` that
is itself a link. No other link is ever followed, and what a command records is
the real path the name resolved to. The retired `current` link
and a link named like a timestamp are reported by the listing with the command
that removes them, and are never read through.

An installation in a real directory under another name has no project name,
and no recipe selects it. The listing says so: for a timestamp directory with
the legacy link that names it, for any other name with the same one sentence.
Nothing renames or moves an installation. An instance kept somewhere else is
selected by pointing the instances root at the directory that holds its project
directory.

THE DESTINATION OF AN INSTALLATION IS THE FOLDER IT IS PLACED IN (owner
2026-12-17, round 6): the instances root unless `--destination` names another
folder. The instance is always `<destination>/<project>/instance`, so the
project name is a single directory name, and nothing an operator passes can put
an installation anywhere but under its project's name. `bootstrap_request`
reads the EXTRA operand of `just bootstrap` by the installer's own option
table: an option is taken only in full and only once, the recipe's own
operands are not taken from EXTRA, and what it hands on is the validated
folder, the validated project and the remaining options, nothing else.

NOTHING HERE REINTERPRETS TYPED TEXT (round 6). A `~` is never expanded: an
unquoted one is the shell's, and a quoted one is a directory called `~`. A path
is resolved ONCE to its full path, where it was typed, by the entry point that
took it: the recipe resolves its file operands and hands the installer full
paths; this module resolves a `--destination` folder, and hands the installer
the full path.

THE INSTANCES ROOT is BATON_INSTANCES_ROOT or ~/baton-instances. It must be
absolute AS TYPED; a relative value is refused as it stands, since a recipe and
the shell that typed it would otherwise read two directories, and a value that
begins with `~` is a relative one. It is validated before anything under
it is read by ONE WALK (review r2, rule R1): one component at a time by `lstat`
and `readlink`, refusing `current` or a bare timestamp name among its
components or in the target of any link on it. What the walk returns is the
root's real path, and every path below is that root joined to a validated name.

A REFUSAL SAYS WHAT IS WRONG AND PRINTS THE FIXED FORM OF THE COMMAND (owner
2026-12-17, round 7). `FORMS` is THE ONE TABLE of them (round 8): for each
recipe the words an operator fills in, which `form` prints as `just --justfile
<absolute justfile> <recipe> <words>`, and the installer's own command, which
it prints as the installed command line. Each is complete: filled in, it runs
from the repository root or anywhere else and does what it names. NOTHING AN OPERATOR TYPED IS PUT BACK INTO A PRINTED COMMAND: no
retry is rebuilt from the request, so there is none to get wrong. The commands
are a structured list (`Refusal.exits`, exits of `baton_v12.exits`), each printed on its own line. A word
to fill in is a `Blank` and is printed bare; every other word (the justfile,
a directory found on disk) is one quoted shell word (review r3, rule N2).

Standard library only, and nothing newer than the ambient `python3` a checkout
is allowed to have: the lifecycle recipes run this before any prepared
environment exists.
"""
import argparse
import collections
import os
import re
import shlex
import stat
import sys

INSTANCES_ENV = "BATON_INSTANCES_ROOT"
RETIRED_LINK = "current"
FILENAME = "instance.json"
HOME = "instance"
TIMESTAMP = re.compile(r"^[0-9]{8}T[0-9]{6}Z\Z")
PATTERN = "[a-z0-9][a-z0-9._-]{0,62}"
NAME = re.compile("^" + PATTERN + r"\Z")
RULING = "(061, owner 2026-12-15)"
RULE = "(061, owner 2026-12-17)"
VERBS = ("channel", "deploy", "instance", "monitor", "start", "status", "stop")
HOPS = 40


class Blank(str):
    """A word of a printed command that the operator fills in. It is printed as it is; every other word is an
    operand and is printed as one quoted shell word. Only this module's own text is ever a Blank. A Blank may
    begin with a `literal` found on disk (`slot`): that part is printed as one quoted shell word."""
    literal = ""


PROJECT = Blank("<project>")
DIRECTORY = Blank("<absolute-directory>")
STAMP = Blank("<timestamp-directory>")
CHECKOUT = "<baton-checkout>"
INSTALLER_COMMAND = "instance bootstrap"
# THE ONE TABLE OF FIXED FORMS: for each recipe, and for the installer's own command, its words. A Blank is filled
# in by the operator. A refusal prints one of these and nothing that was typed (tests/tools/test_deploy.py fills
# in and runs every entry). The installer's names the repository too, so that it installs from a bundle, which
# is no checkout to clone from.
FORMS = {"bootstrap": (Blank("<inputs.json>"), PROJECT), "deploy": (PROJECT, Blank("<version|staged-id>")),
         "channel": (PROJECT, Blank("<dev|release>")), "start": (PROJECT,), "stop": (PROJECT,), "status": (PROJECT,),
         "monitor": (PROJECT,), "instance": (PROJECT,), "releases": (),
         INSTALLER_COMMAND: ("--inputs", Blank("<inputs.json>"), "--project", PROJECT, "--repository-source", Blank("<repository>"))}

# What a selected project is: the real path of its instance.json, its name, and the one word that selects it again
# in any recipe, which is the name.
Selection = collections.namedtuple("Selection", "place project word")


def _shared(name):
    """A standard-library-only shared module `baton_v12.<name>`. The lifecycle recipes run this module under the
    ambient `python3` from a checkout, where `src` is not on the path; there it is loaded from its file beside this
    one."""
    import importlib
    try:
        return importlib.import_module("baton_v12." + name)
    except ImportError:
        import importlib.util
        place = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "baton_v12", name + ".py")
        spec = importlib.util.spec_from_file_location("baton_v12_" + name, place)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


def _exits():
    """THE ONE exit facility, `baton_v12.exits` (08I)."""
    return _shared("exits")


# One printed command of a refusal, before it is carried: its exit label, its words (a Blank where the operator
# fills one in, so its position is kept for the printed line) and the prose it is printed under.
Form = collections.namedtuple("Form", "label words text")


class Refusal(Exception):
    """An operator-facing refusal. `why` is prose; `exits` are exits (`baton_v12.exits`: plain argv, the Blanks as
    `fill`), each command runnable verbatim once its <blanks> are replaced; `lines` are their printed lines
    (`joined`), rendered from the Forms while each Blank is still known by its position."""

    def __init__(self, why, forms=()):
        forms = list(forms)
        self.why = why
        self.lines = [joined(one.words) for one in forms]
        _exits().attach(self, [_exits().exit(one.label, one.words, one.text, [word for word in one.words if isinstance(word, Blank)])
                               for one in forms])
        super().__init__(why + "".join("\n  " + text + ":\n    " + line for text, line in self.printed()))

    def printed(self):
        """(what it does, its printed line) of each command this refusal carries."""
        return [(one["text"], line) for one, line in zip(self.exits, self.lines)]


class _Met(Exception):
    """The walk met retired name `part` at `at`: a component of the path itself (`link` is None) or of the target
    of `link`."""

    def __init__(self, part, at, link):
        self.part, self.at, self.link = part, at, link
        super().__init__(part)


class _Loop(Exception):
    """The walk met more links than any real path has: a loop of links."""


class _NoLegacyLink(Exception):
    """`<instances root>/<project>` is a link, and not a name link: one to a real directory directly under the root
    that holds an installation."""


def retired(name):
    return name == RETIRED_LINK or TIMESTAMP.match(name) is not None


def project_name(name):
    """Whether `name` is a project name (rule B): the whole word, so a trailing line break is not one."""
    return type(name) is str and NAME.match(name) is not None and name != RETIRED_LINK


def _mode(path):
    try:
        return os.lstat(path).st_mode
    except (OSError, ValueError):
        return 0


def _is_link(path):
    return stat.S_ISLNK(_mode(path))


def _is_dir(path):
    return stat.S_ISDIR(_mode(path))


def _is_file(path):
    return stat.S_ISREG(_mode(path))


def source_justfile():
    """The v12 justfile of the checkout this file is in, or None outside one (an installed bundle)."""
    found = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))), "justfile")
    return found if os.path.isfile(found) else None


def shown(word):
    """One shell word: a Blank as it is, for the operator to replace (its `literal` quoted); anything else quoted."""
    if isinstance(word, Blank):
        return (shlex.quote(word.literal) if word.literal else "") + str(word)[len(word.literal):]
    return shlex.quote(str(word))


def joined(words):
    """THE printed line of these words: each `shown`."""
    return " ".join(shown(word) for word in words)


def recipe_argv(words, justfile=None):
    """THE ONE `just` argv of a v12 source (dev) recipe that runs from ANY directory: the justfile by absolute path
    (R3). From an installed bundle, which knows no checkout, the path is a blank to fill in."""
    justfile = source_justfile() if justfile is None else justfile
    return ["just", "--justfile", justfile or Blank(CHECKOUT + "/v12/justfile"), *words]


def command(words, justfile=None):
    """The printed line of `recipe_argv`: each word quoted, a Blank as it is."""
    return joined(recipe_argv(list(words), justfile))


def slot(root):
    """`<instances root>/<project>` as one word of a printed command: the root quoted, the name left to fill in."""
    word = Blank(root + "/" + PROJECT)
    word.literal = root + "/"
    return word


def _typed(path):
    return [part for part in path.split("/") if part]


def _walk(start, parts, named=False):
    """The real path of `parts` from real directory `start`, one component at a time by lstat and readlink (R1).

    Raises _Met at the first retired name, among the components or in the target of a link met on the way, and
    _Loop at a loop of links. `named` is for discovery of a directory by its real path: a real directory is
    passed whatever it is called, and a link with a retired name still is not followed."""
    pending = [(part, None) for part in reversed(parts)]
    place, hops = start, 0
    while pending:
        part, led = pending.pop()                   # led: the link whose target named this part
        if part in ("", "."):
            continue
        if part == "..":
            place = os.path.dirname(place)
            continue
        here = os.path.join(place, part)
        link = _is_link(here)
        if retired(part) and not (named and _is_dir(here)):
            raise _Met(part, here, led)
        if not link:
            place = here
            continue
        hops += 1
        if hops > HOPS:
            raise _Loop(here)
        target = os.readlink(here)
        if target.startswith("/"):
            place = "/"
        pending.extend((one, here) for one in reversed(target.split("/")))
    return place


def _said(what, met, rule):
    """Why something with a retired name on its path is refused, naming exactly what was met and where."""
    which = ("`" + RETIRED_LINK + "`, the retired instance link" if met.part == RETIRED_LINK
             else "the timestamp " + met.part + ", the retired way to name an instance")
    how = " names " if met.link is None else " leads through the link " + met.link + " to "
    return what + how + which + " " + RULING + ": " + rule


def invalid(name):
    """THE ONE THING SAID OF A WORD THAT IS NO PROJECT NAME (owner 2026-12-17: "we can just say 'invalid name and
    explain why'"). The word is refused as it stands: nothing in it is resolved, looked up, renamed or guessed at."""
    if name == RETIRED_LINK:
        why = "`current` is the retired instance link's name, which no recipe takes or follows"
    elif TIMESTAMP.match(name):
        why = "a timestamp is the retired way to name an instance"
    elif "/" in name or name in (".", ".."):
        why = "it is a path, and a project is named, never located"
    elif len(name) > 63:
        why = "it is longer than 63 characters"
    elif re.match("[a-z0-9]", name) is None:
        why = "it does not start with a lowercase letter or a digit"
    else:
        why = "it has a character other than lowercase letters, digits, `.`, `_` and `-`"
    return ("invalid project name " + repr(name) + ": " + why + " (a project name is one directory name matching "
            + PATTERN + ", not 'current')")


def form_of(recipe, justfile=None, text=None):
    """The Form of `recipe`: ITS FIXED FORM, the words of FORMS left to fill in, under `text` when given. This is
    the one thing a refusal prints as the way on; nothing an operator typed is put back into a command."""
    words = list(FORMS[recipe])
    blanks = [word for word in words if isinstance(word, Blank)]
    label = "the command" + (", replacing " + ", ".join(blanks[:-1]) + " and " + blanks[-1] if len(blanks) > 1 else ", replacing " + blanks[0] if blanks else "")
    if recipe == INSTALLER_COMMAND:
        from tools import command_errors
        return Form(recipe, command_errors.installed_argv(recipe.split()) + words, text or label)
    return Form(recipe, recipe_argv([recipe] + words, justfile), text or (label if recipe != "releases" else "list the instances and their project names"))


def form(recipe, justfile=None):
    """(what to do, the command line) of `form_of`."""
    one = form_of(recipe, justfile)
    return one.text, joined(one.words)


def instances_root(environ=None):
    """The instances root: absolute AS TYPED, and validated by the walk before anything is read under it. What is
    returned is its real path. Nothing in what an operator set is expanded or resolved against a directory, so a
    relative value, which is what one that begins with `~` is, is refused as it stands."""
    environ = os.environ if environ is None else environ
    default = os.path.join(environ.get("HOME") or os.path.expanduser("~"), "baton-instances")
    named = environ.get(INSTANCES_ENV) or ""
    said = INSTANCES_ENV + "=" + repr(named) if named else "the default instances root " + default
    fix = [Form("export", ["export", Blank(INSTANCES_ENV + "=" + DIRECTORY)], "set it to the full path of a directory "
                   "that no retired name leads to, replacing " + DIRECTORY + ", then run the command again")]
    if named and not os.path.isabs(named):
        raise Refusal(said + " is not an absolute path. A recipe does not run in the directory it was typed in, and only "
                      "your shell expands a `~`, and only an unquoted one, so the value would name another directory than "
                      "your shell does. Nothing was read, expanded or changed.", fix)
    try:
        return _walk("/", _typed(named or default))
    except _Met as met:
        raise Refusal(_said(said, met, "the instances root is one real directory that no retired name leads to. "
                            "Nothing under it was read, followed or changed."), fix) from None
    except _Loop as loop:
        raise Refusal(said + " leads into a loop of links at " + str(loop) + ". Nothing was read or changed.", fix) from None


def inside(start, parts):
    """Discovery under real directory `start` (review r3, rule N3; the custody scan): (the real path of `parts`
    there, None), or (None, what was not followed) when reaching it would meet a retired name or a loop of
    links. The walk that validates the instances root, so discovery follows nothing that it would not."""
    try:
        return _walk(start, list(parts)), None
    except _Met as met:
        return None, met.link or met.at
    except _Loop as loop:
        return None, str(loop)


def real_directory(path):
    """The real path of a directory an operator or a record named for discovery, or None when reaching it would
    follow a retired link or a loop of links. A real directory may have any name, a timestamp included: that is
    where a legacy installation is kept."""
    try:
        return _walk("/", _typed(path), named=True)
    except (_Met, _Loop):
        return None


def _installed(home):
    """The instance.json of the installation in real directory `home`, or None: `instance` is a real directory
    and `instance.json` a regular file, each by lstat."""
    place = os.path.join(home, HOME, FILENAME)
    return place if _is_dir(os.path.join(home, HOME)) and _is_file(place) else None


def directory_name(word):
    """Whether `word` is the name of an installation's directory under the root: a project name or a timestamp."""
    return type(word) is str and (TIMESTAMP.match(word) is not None or project_name(word))


def _named(root, target):
    """Whether link text `target` names an installation directly under `root` (a name link, 08D): exactly the name
    of a real directory there, a project directory or a timestamp directory, that holds an installation."""
    return directory_name(target) and _is_dir(os.path.join(root, target)) and _installed(os.path.join(root, target)) is not None


def _home(root, name):
    """The real directory project `name` names under validated `root` (rule B): `<root>/<name>` when that is a
    real directory, the directory beside it when it is a name link to one (a team name or the legacy link), None
    when it is neither a directory nor a link. A NAME LINK NAMES AN INSTALLATION THAT IS THERE (round 7): a link
    to anything else, an empty timestamp directory included, raises _NoLegacyLink. Nothing else is followed."""
    at = os.path.join(root, name)
    if _is_dir(at):
        return at
    if not _is_link(at):
        return None
    target = os.readlink(at)
    if not _named(root, target):
        raise _NoLegacyLink(at)
    return os.path.join(root, target)


def _no_legacy_link(at):
    return ("the link " + at + " is not a project's name link, and a recipe follows no other " + RULE + ": a project is a "
            "real directory, or a link whose text is exactly the name of a directory beside it that holds an "
            "installation")


def installations(root):
    """[(project or None, real instance.json, the directory under the root it is kept in)] for the listing:
    every project, and every other real directory under the validated root that holds an installation no
    project names. Each installation once; no link but a legacy project link is read through."""
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        entries = []
    rows, held = [], set()
    for own in (True, False):                       # a directory's own name comes before a link to it
        for name in entries:
            if not project_name(name) or _is_dir(os.path.join(root, name)) is not own:
                continue
            try:
                home = _home(root, name)
            except _NoLegacyLink:
                continue
            place = _installed(home) if home is not None else None
            if place is not None and place not in held:
                held.add(place)
                rows.append((name, place, os.path.basename(home)))
    for entry in entries:
        place = _installed(os.path.join(root, entry)) if _is_dir(os.path.join(root, entry)) else None
        if place is not None and place not in held:
            rows.append((None, place, entry))
    return sorted(rows, key=lambda row: (row[0] or row[2], row[1]))


def retired_links(root):
    """Every retired link still on disk under the validated instances root: `current` and timestamp-named links
    directly under it, and a `<project>/current` of the layout before. Found by lstat; none is followed."""
    found = []
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return found
    for entry in entries:
        here = os.path.join(root, entry)
        if _is_link(here) and retired(entry):
            found.append(here)
        elif _is_dir(here) and _is_link(os.path.join(here, RETIRED_LINK)):
            found.append(os.path.join(here, RETIRED_LINK))
    return found


def removal(link):
    """The command that removes retired `link` ONLY after a search that ran and found no process naming it, and
    only while it is still a link: `pgrep` exits 0 when it lists users, 1 when there are none, and anything else
    when the search itself failed, and whatever else has taken the link's place since is left alone."""
    pattern = re.sub(r"([\\.^$*+?(){}|\[\]])", r"\\\1", link + "/")
    return ("pgrep -af -- " + shlex.quote(pattern) + "; [ $? -eq 1 ] && [ -L " + shlex.quote(link) + " ] && rm -- "
            + shlex.quote(link))


def unnamed(directory, root):
    """(what the listing says, the command or None) of the installation it found in `<root>/<directory>`, which no
    project names. A timestamp directory keeps its path and is named by the legacy link, which is printed. A
    directory under any other name has an invalid project name, and that is all that is said: nothing renames
    or moves an installation (owner 2026-12-17)."""
    if TIMESTAMP.match(directory):
        return ("no project names it; it keeps its path, and this link names it, replacing " + PROJECT,
                joined(["ln", "-s", "--", directory, slot(root)]))
    return (invalid(directory) + "; no recipe selects it", None)


def select(chosen, verb, environ=None, justfile=None):
    """The Selection project `chosen` names, or a Refusal that says what is wrong and prints the fixed form of
    recipe `verb` and the listing."""
    root = instances_root(environ)
    exits = [form_of(verb, justfile), form_of("releases", justfile)]
    if not chosen:
        raise Refusal("no project was named. Nothing was changed.", exits)
    if not project_name(chosen):
        raise Refusal(invalid(chosen) + ". Nothing was followed or changed.", exits)
    try:
        home = _home(root, chosen)
    except _NoLegacyLink as link:
        raise Refusal(_no_legacy_link(str(link)) + ". Nothing was followed or changed.", exits) from None
    place = _installed(home) if home is not None else None
    if place is None and home is not None and _is_link(os.path.join(home, HOME)):
        raise Refusal(os.path.join(home, HOME) + " is a link, and a recipe follows no link but a project's name "
                      "link " + RULE + ". Nothing was followed or changed.", exits)
    if place is None:
        raise Refusal("there is no instance named " + repr(chosen) + " under " + root + " (no "
                      + os.path.join(root, chosen, HOME, FILENAME) + "). Nothing was followed or changed.", exits)
    return Selection(place, chosen, chosen)


def resolve(chosen, verb, environ=None, justfile=None):
    """The real absolute instance directory project `chosen` names, or a Refusal (see `select`)."""
    return os.path.dirname(select(chosen, verb, environ, justfile).place)


# -- the team name (08D, finding D51) ---------------------------------------------------------------------------
#
# ONE STABLE NAME PER TEAM, IN THE FOLDER ITS INSTANCES ARE PLACED IN, never machine-wide: `<folder>/<team>` is a name
# link to the directory of the team's live instance, so `<folder>/<team>/instance/instance.json` is the instance a
# team's scripts, `status` and `tui` name across releases. A later release is installed fresh under a new project
# name and records the same team name (`bootstrap --team`); `job load` on it moves the name in one step (a rename of a
# new link over the old one), refusing while the instance the name leaves still serves. An instance whose recorded
# team name names another directory is RETIRED, and says so when opened (`instance.team_notice`).


def beside(destination):
    """(the folder, the directory name) of instance directory `destination`, `<folder>/<directory>/instance`, by its
    real path: a legacy installation's directory is its timestamp directory."""
    home = os.path.dirname(os.path.realpath(destination))
    return os.path.dirname(home), os.path.basename(home)


def team_name(folder, team, directory):
    """What team name `team` in `folder` names, for the installation in `<folder>/<directory>`: None when there is no
    such name yet, else the directory it names now (`directory` itself, or the team's live instance before this
    one). A Refusal when `team` is no project name, is that directory's own name, or `<folder>/<team>` is not a
    name link (a real directory, a file, or a link to anything but an installation beside it)."""
    if not project_name(team):
        raise Refusal("invalid team name " + repr(team) + ": a team name follows the project-name rule; "
                      + invalid(team).split(": ", 1)[1])
    if team == directory:
        raise Refusal("the team name " + repr(team) + " is the name of the instance's own directory; a team name is "
                      "a link beside the project directories, so it is none of them")
    at = os.path.join(folder, team)
    if not os.path.lexists(at):
        return None
    target = os.readlink(at) if _is_link(at) else None
    if target is None:
        raise Refusal(at + " is a real directory or file, so it is no team name; a team name is a link beside the "
                      "project directories naming the live one. Choose another team name")
    if target != directory and not _named(folder, target):
        raise Refusal("the link " + at + " names " + repr(target) + ", which is no installation directory beside it, so "
                      "it is no team name. Remove that link or choose another team name")
    return target


def predecessor(destination, team):
    """08D review r2: THE TEAM'S INSTANCE BEFORE THIS ONE, recorded in instance.json at installation (`bootstrap
    --team`) as `team_predecessor`: the directory the team name names while instance directory `destination` is
    installed, or None when it names none yet (or this one). A load moves the name only from it, so an instance
    another later one superseded never takes the name back; and whether this instance awaits its load or is retired
    is read from it, with nothing written after the move. A Refusal as `team_name` says."""
    folder, directory = beside(destination)
    held = team_name(folder, team, directory)
    return None if held in (None, directory) else held


def name_instance(destination, team):
    """THE ONE MOVE OF A TEAM NAME: make `<folder>/<team>` name instance directory `destination`'s own directory in
    one step, created when absent and otherwise replaced by renaming a new link over it (a directory is never
    replaced), with `folder` synced. A name that already names it is synced again, so rerunning after a failed sync
    makes the move durable. Returns the directory it named before, or None. A Refusal as `team_name` says."""
    folder, directory = beside(destination)
    before = team_name(folder, team, directory)
    at = os.path.join(folder, team)
    if before in (None, directory):
        if before is None:
            os.symlink(directory, at)
        _shared("durable").sync_directory(folder)
    else:
        moving = os.path.join(folder, "." + team + ".moving-" + str(os.getpid()))
        os.symlink(directory, moving)
        try:
            _shared("durable").move(moving, at)     # the one file replacer: rename over the name, then sync the folder
        except BaseException:
            if os.path.lexists(moving):              # the rename did not happen
                os.unlink(moving)
            raise
    return before


def names_instance(destination, team):
    """After `name_instance` failed: does the team name already name instance directory `destination`'s own
    directory (the link was made or renamed, and only the folder's sync failed)? False when it cannot be read."""
    folder, directory = beside(destination)
    try:
        return team_name(folder, team, directory) == directory
    except (Refusal, OSError):
        return False


def team_target(destination, team):
    """(the team name's path, the real directory it names, or None) for instance directory `destination` and its
    recorded team name: resolved by `_home`, the one validated resolver, so a dangling link or one to anything but
    an installation names nothing. Nothing is followed or changed."""
    if not project_name(team or ""):
        return None, None
    folder, _ = beside(destination)
    at = os.path.join(folder, team)
    if not _is_link(at):
        return at, None
    try:
        return at, _home(folder, team)
    except _NoLegacyLink:
        return at, None


# The installer's own options (`tools.bootstrap`), as `just bootstrap` reads its EXTRA operand: None for a flag, () for
# an option that takes any value, or the values it takes. tests/tools/test_deploy.py pins this to the real parser.
INSTALLER = {"--inputs": (), "--example-inputs": None, "--project": (), "--destination": (), "--distro": (),
             "--repository-source": (), "--channel": ("dev", "release"), "--no-repositories": None, "--team": ()}
OPERANDS = ("--inputs", "--project", "--distro")           # the recipe's own positional operands
NOTHING = ". Nothing was followed, built or changed."


def _folder(typed, where):
    """The full real path of the folder `--destination` named, resolved ONCE where it was typed: a relative one
    against `where`, and a `~` is a directory called `~`. By the walk; a Refusal when a retired name leads to it."""
    try:
        return _walk("/", _typed(os.path.join(where, typed)))
    except _Met as met:
        raise Refusal(_said("--destination " + repr(typed), met, "the folder an installation is placed in is one real "
                            "directory that no retired name leads to")) from None
    except _Loop as loop:
        raise Refusal("--destination " + repr(typed) + " leads into a loop of links at " + str(loop)) from None


def _placed(root, project):
    """The real directory project `project` is installed in under validated folder `root`: `<root>/<project>/instance`,
    or for a project whose legacy link names a timestamp directory the real path there, which its records hold.
    Or a Refusal that says why not."""
    at = os.path.join(root, project)
    try:
        home = _home(root, project)
    except _NoLegacyLink as link:
        raise Refusal(_no_legacy_link(str(link))) from None
    if home is None and os.path.lexists(at):
        raise Refusal(at + " is neither a directory nor a project's name link, so nothing is installed there")
    if _is_link(at) and TIMESTAMP.match(os.readlink(at)) is None:
        raise Refusal(at + " is a team name, the link to " + os.readlink(at) + ", and an installation goes into its "
                      "project's own directory: install under a new project name, naming " + project + " as its team "
                      "name, and `job load` on the new instance moves the team name to it")
    home = at if home is None else home
    if _is_link(os.path.join(home, HOME)):
        raise Refusal(os.path.join(home, HOME) + " is a link, and nothing is installed through a link but a project's "
                      "name link " + RULE)
    return os.path.join(home, HOME)


def placement(project, parent=None, where=None, environ=None):
    """THE INSTALLER'S OWN CHECK (`tools.bootstrap`): the real absolute directory an installation of `project` goes
    to, `<parent>/<project>/instance`, or a Refusal that says why not. `parent` is the folder `--destination`
    named, resolved once where it was typed, and without one the instances root."""
    root = instances_root(environ) if parent is None else None
    try:
        root = _folder(parent, os.getcwd() if where is None else where) if root is None else root
        if not project:
            raise Refusal("--destination names the folder an installation is placed in, as <folder>/<project>/instance, "
                          "and no project was named")
        if not project_name(project):
            raise Refusal(invalid(project))
        return _placed(root, project)
    except Refusal as refusal:
        raise Refusal(refusal.why + NOTHING) from None


def bootstrap_request(project="", distro="", extra="", where=None, environ=None, justfile=None):
    """What `just bootstrap INPUTS [PROJECT] [DISTRO] [EXTRA]` hands the installer after its file operands: the
    words `--destination <folder> --project <project>` of an installation, each validated, then EXTRA's options.
    Or a Refusal that says everything that is wrong and prints the fixed form of the recipe.

    THE DESTINATION IS THE FOLDER THE INSTALLATION IS PLACED IN, the instances root unless EXTRA names another with
    `--destination`, and the instance is always `<folder>/<project>/instance`. EXTRA is read by the installer's
    own option table: an option is taken only in full and only once, and the recipe's own operands are not taken
    from it. So nothing in EXTRA can replace the project's placement or any other piece the recipe validated.
    `--example-inputs` installs nothing, so an installation does not take it (round 7).

    The folder `--destination` names and a `--repository-source` are resolved here, once, against `where`, and
    handed on as full paths. Nothing expands a `~`."""
    where = os.getcwd() if where is None else where
    wrong = [repr(word) + " begins with `-` in the " + slot_ + " slot, which takes " + takes + "; an installer option goes in EXTRA, after PROJECT and DISTRO"
             for slot_, word, takes in (("PROJECT", project, "a project name"), ("DISTRO", distro, "a runtime directory")) if word.startswith("-")]
    project, slotted = "" if project.startswith("-") else project, bool(wrong)
    try:
        words = shlex.split(extra)
    except ValueError as failure:
        words = []
        wrong.append("EXTRA " + repr(extra) + " is not a list of shell words (" + str(failure) + "), so none of it was taken")
    given, at = {}, 0
    while at < len(words):
        word = words[at]
        name, valued, value = word.partition("=")
        at += 1
        full = name if name in INSTALLER else None
        if full is None and name.startswith("--") and len(name) > 2:
            meant = [one for one in INSTALLER if one.startswith(name)]
            if meant:
                wrong.append(repr(word) + " abbreviates " + " or ".join(meant) + ", and an option is taken only in full")
                full = meant[0] if len(meant) == 1 else None
                if full is None:
                    continue
        if full is None:
            wrong.append(repr(word) + " is not an option of the installer")
            continue
        if INSTALLER[full] is None:
            if valued:
                wrong.append(full + " takes no value")
            value = True
        elif not valued:
            if at >= len(words) or words[at].startswith("-"):
                wrong.append(full + " needs a value")
                continue
            value, at = words[at], at + 1
        if value == "":
            wrong.append(full + " needs a value")
            continue
        if full in OPERANDS:
            wrong.append(full + " is the recipe's own operand (INPUTS, PROJECT, DISTRO) and is not taken from EXTRA")
        elif full == "--example-inputs":
            wrong.append(full + " prints an example document and installs nothing, so the recipe does not take it; the "
                         "installer prints one when it is given alone")
        elif full in given:
            wrong.append(full + " is given twice")
        elif INSTALLER[full] and value not in INSTALLER[full]:
            wrong.append(full + " " + repr(value) + " is not one of " + ", ".join(INSTALLER[full]))
        else:
            given[full] = value
    if "--repository-source" in given:
        given["--repository-source"] = os.path.realpath(os.path.join(where, given["--repository-source"]))
    typed, root = given.pop("--destination", None), None
    if typed is not None and not project and not slotted:
        wrong.append("--destination names the folder an installation is placed in, as <folder>/<project>/instance, "
                     "and no project was named")
    if project and not project_name(project):
        wrong.append(invalid(project))
    try:
        root = _folder(typed, where) if typed is not None else instances_root(environ) if project else None
        if root is not None and project_name(project):
            _placed(root, project)
    except Refusal as refusal:
        if refusal.exits:                           # the instances root: its own refusal, with the export that sets it
            raise
        wrong.append(refusal.why)
    if wrong:
        raise Refusal("; ".join(wrong) + NOTHING, [form_of("bootstrap", justfile)])
    rest = [word for name in INSTALLER if name in given for word in ([name] if given[name] is True else [name, given[name]])]
    return (["--destination", root, "--project", project] if project else []) + rest


def promote(environ=None, justfile=None):
    """The Refusal `just promote` answers with: the fixed forms of what replaced it."""
    root = instances_root(environ)
    return Refusal("`just promote` and " + os.path.join(root, RETIRED_LINK) + " are retired " + RULING + ": an "
                   "instance is named by its project and upgraded in place. Nothing was selected or changed.",
                   [form_of("deploy", justfile, "upgrade a project in place, replacing " + " and ".join(FORMS["deploy"])),
                    form_of("bootstrap", justfile, "install a new project into its own directory, replacing "
                              + " and ".join(FORMS["bootstrap"])),
                    Form("link", ["ln", "-s", "--", STAMP, slot(root)], "an installation kept under a timestamp directory "
                            "keeps its path and is named by a link beside it, replacing " + STAMP + " and " + PROJECT)])


def main(argv=None, stream=sys.stdout, environ=None):
    parser = argparse.ArgumentParser(prog="instance_name", description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("verb", choices=VERBS + ("bootstrap", "promote"))
    parser.add_argument("operands", nargs="*")
    parser.add_argument("--where", default=None, help="the directory `just bootstrap` was typed in")
    parser.add_argument("--justfile", default=None, help="the source justfile a printed command names")
    taken = parser.parse_args(argv)
    try:
        if taken.verb == "promote":
            raise promote(environ, taken.justfile)
        if taken.verb == "bootstrap":
            # PROJECT DISTRO EXTRA. What comes back is the installer's words, NUL-ended so that each one is whole
            # whatever it holds.
            project, distro, extra = (taken.operands + ["", "", ""])[:3]
            stream.write("".join(word + "\0" for word in bootstrap_request(project, distro, extra, taken.where, environ, taken.justfile)))
        else:
            print(resolve((taken.operands + [""])[0], taken.verb, environ, taken.justfile), file=stream)
    except Refusal as refusal:
        print("refused: " + str(refusal), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":                                  # pragma: no cover
    raise SystemExit(main())
