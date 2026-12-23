"""W386308 -- the read-only terminal interface for watching v12 Jobs, first slice.

The list and phase detail use the shared status read model. From a selected
Job detail, the inbox reads that Job's canonical main conversation separately;
message bodies never enter the all-Jobs snapshot. File-only exports explicitly
report that a thread source is unavailable. All reads are observational: no
acknowledgement, answer, execution or inbox delivery cursor is recorded.

THE TERMINAL IS THE THIN PART. `settle`, `step` and `frame` are pure: a state
value, a key name and a snapshot go in; a state value and text lines come out.
`Session` prepares complete views on one background reader and adopts them on
the UI thread. `run` alone touches `curses`; navigation and painting use the
last complete view even while the next read is blocked.

SELECTION IS AN IDENTITY, NEVER A ROW NUMBER: a `job_id` in the list and a
`stage_id` in the detail. A selected Job or phase that is not in the current
snapshot is shown as one line saying so, and stays selected until the operator
moves; old content is never shown as current.
"""
import argparse
import copy
import dataclasses
import os
import queue
import re
import signal
import sys
import threading
import shlex
import textwrap
import time

from baton_v12.fault_detail import sentence as fault_sentence
from tools import job_observation, job_viewer
from baton_v12.job_manager import project_views, work_views, job_archive

__all__ = ["MIN_ROWS", "MIN_COLUMNS", "INTERVAL_SECONDS", "BLINK_SECONDS",
           "DECISION_NEEDED", "ABSENT", "PAGES", "State", "View", "Frame", "Session",
           "view_of", "job_identity", "settle", "step", "frame", "command", "row_attribute", "key_name",
           "Command", "COMMANDS", "BINDINGS", "EVERYWHERE", "HELP_PAGE", "complete", "main"]

# Below this the two screens cannot say anything useful; the program says so
# on one line and redraws when the terminal grows.
MIN_ROWS = 8
MIN_COLUMNS = 60

# `monitor`'s own default cadence (`tools.stack`): one read per interval.
INTERVAL_SECONDS = 5.0

# The one headline `n` looks for, as the read model spells it.
DECISION_NEEDED = "DECISION"

# W00P (porting v11 W33/W105/W336): how long a true headline transition keeps
# its whole visible index row blinking, in ELAPSED seconds of the session's
# own clock — not refresh ticks, so the cue expires without input, another
# key, or an extra store read. 07I: the cue follows the Job (its work id), not
# a row key; a change of its headline, live labels or archive state arms it,
# and a Job just archived keeps its row (ARCHIVED) for it.
BLINK_SECONDS = 3.0
ABSENT = " — not in the current snapshot"

LIST, DETAIL, THREAD, WORKERS = "list", "detail", "thread", "workers"
# 067: the page `:help` opens. (`HELP` below is the `?` key's legend.)
HELP_PAGE = "help"
# 083 (owner 2026-12-20): THE ONE LIST OF VIEWS, (tab name, screen), in tab
# order. Every view's title starts with a tab per entry (`tab_bar`); a later
# view (e.g. Teams) gets its tab by being added here.
VIEWS = (("Jobs", LIST), ("Workers", WORKERS), ("Help", HELP_PAGE))

LIST_KEYS = " ? help   : cmd   / search   L labels    ↑↓ select   Enter open   p project   a archive filter   r read now   q quit"
WORKERS_KEYS = " ↑↓ PgUp/PgDn Home/End | :jobs list | Esc back | r read | q quit"
DETAIL_KEYS = " i inbox  d diagnostics  ↑↓ phase  Esc back  r read  q quit"
# When the selected phase has more lines than the screen: ↑↓ move through its
# lines first and reach the neighbouring phase only at its first or last line.
# 094: `d` (diagnostics) joins both bars, which stay whole at 80 columns.
SCROLL_KEYS = " i inbox  d diagnostics  ↑↓ lines (%d above, %d below)  Esc back  r read  q quit"
ABSENT_KEYS = " Esc back   r read now   q quit"
HELP_KEYS = " ↑↓ PgUp/PgDn Home/End | Esc back | : cmd | q quit"

# 067: the single-key bindings of each screen, as `:help` lists them for the
# screen it was opened from. The bars above stay short hints (058: keys only);
# these say every key a screen answers, alternates included, and exactly what
# it does THERE: a key whose act differs by screen is in each screen's table,
# never in `EVERYWHERE`.
EVERYWHERE = ((":", "open the command line (Tab completes, Enter runs, Esc cancels)"),
              ("?", "explain the rows, markers and cells"),
              ("r", "read the snapshot now (in a Job's main inbox, its messages too)"),
              ("P", "show the next project; when the selected Job is not in it, the Job list opens"),
              ("a", "show the next archive filter (visible, archived, all) on the Job list, from its first Job"),
              ("q Ctrl-C", "quit; nothing in the instance is affected"))
_SCROLL = (("↑↓ k j", "scroll one line"), ("PgUp/PgDn", "scroll one page"), ("Home/End g G", "go to the first or last line"))
_BACK = "Esc h ← Backspace"
_PROJECT = ("p", "show the next project, as P does")
BINDINGS = {
    LIST: (("↑↓ k j", "select the previous or next Job"),
           ("PgUp/PgDn", "move the selection one page"),
           ("Home/End g G", "select the first or last Job"),
           ("Enter l →", "open the selected Job's Details"),
           ("/", "search Job names and IDs (Enter commits, Esc cancels)"),
           ("n", "go to the next hit, while a search is committed"),
           ("p", "go to the previous hit while a search is committed; otherwise show the next project, as P does"),
           (_BACK, "clear the committed search"),
           ("L", "edit the label filter (+include -exclude, each a regex matched against the whole label; Enter commits, Esc cancels)")),
    DETAIL: (("↑↓ k j", "select the previous or next phase; a phase or the Job information taller than the screen scrolls line by line first"),
             ("PgUp/PgDn", "the same, one page at a time"),
             ("Home/End g G", "select the first or last phase; in the Job information, go to its first or last line"),
             ("i", "open the Job's main inbox (a Job with a Run)"),
             ("d", "show or hide the diagnostics: every phase's attempts, identities, times, log paths, lifecycle steps and model "
                   "detail, exactly as before; without them each phase shows its rounds in plain words"),
             _PROJECT,
             (_BACK, "return to the Job list")),
    THREAD: _SCROLL + (_PROJECT, (_BACK, "return to the Job's Details")),
    WORKERS: _SCROLL + (_PROJECT, (_BACK, "return to the Job list")),
}
NO_RUN_NOTE = "A Job without a Run has no phases: in its Details the movement keys scroll the lines."
SCREEN_NAMES = {LIST: "the Job list", DETAIL: "a Job's Details", THREAD: "a Job's main inbox", WORKERS: "the workers page"}


@dataclasses.dataclass(frozen=True)
class State:
    """Everything the two screens remember between keys and refreshes."""

    project: object = None
    archive: str = "visible"
    screen: str = LIST
    job_id: object = None       # Job ID or (authority UUID, Work ID); never a display name
    job_at: int = 0             # where it last sat, so a vanished one keeps its place
    job_top: int = 0            # first body line shown on the list
    stage_id: object = None     # the selected phase's identity on the detail screen
    stage_at: int = 0
    stage_top: int = 0
    thread_line: int = 0        # independent scrolling in the selected Job main thread
    stage_line: int = 0         # lines of the selected phase scrolled past, when it is taller than the screen
    info: bool = False          # 05N: the Run detail's Job information block holds the movement keys
    info_line: int = 0          # lines of that block scrolled past
    diagnostics: bool = False   # 094: `d` on a Run's Details: every diagnostic, as before; else the rounds in plain words
    workers_line: int = 0       # lines of the workers page scrolled past
    help_topic: str = ""        # 067: the command the help page explains; "" lists every command
    help_line: int = 0          # lines of the help page scrolled past
    help_from: str = LIST       # the screen `:help` was opened from: Esc returns there, and its keys are listed
    query: str = ""
    labels: str = ""
    editing: str = ""
    draft: str = ""
    message: str = ""           # one command-line answer (unknown command, Tab's candidates); any key clears it
    quit: bool = False
    version: str = ""           # 07J: `stack_command.version_line()`, read once at start; it ends every page title
    retired: str = ""           # 08D: `instance.team_notice`, read once at start; painted under every page title (`spare` counts it)
    host: tuple = ()            # 098: `host_forms()`, the host's load and memory, longest first; read on each refresh tick
    site: tuple = ()            # 098: `site_forms()`, the instance's team and project, longest first; from each painted snapshot


@dataclasses.dataclass(frozen=True)
class View:
    """The read model's answer for one snapshot: Jobs in the snapshot's own order."""

    thread: object = None
    thread_failure: object = None
    failure: object = None
    transitions: tuple = ()    # (former row key, the same Job's row key now)
    jobs: tuple = ()            # ((job_id, job_view dict, job document), ...)
    document: object = None     # 05N: the snapshot document and its observation time, so the keys
    observed_at: object = None  # and the paint compute Details from the SAME complete lines
    rounds: object = None       # 094: the selected Run's recorded exchange (`job_status.read_rounds`), read on Details
    rounds_failure: object = None

    def ids(self):
        return [one[0] for one in self.jobs]

    def job(self, job_id):
        for one in self.jobs:
            if one[0] == job_id:
                return one
        return None

    def stages(self, job_id):
        held = self.job(job_id)
        return [] if held is None else [phase["stage_id"] for phase in held[1]["phases"]]


@dataclasses.dataclass(frozen=True)
class Frame:
    lines: tuple                # exactly `rows` lines, each at most `columns` wide
    selected: object            # index into `lines` of the selected row, or None
    state: State                # the state with its scroll offset as painted
    highlights: tuple = ()      # (row, start, end), rendered search occurrences
    blinking: tuple = ()        # indices into `lines` of index rows whose Job's headline, labels or archive state just changed
    tab: tuple = ()             # 083: (start, end) cells of the current view's tab in the title row (row 0), or ()


def view_of(snapshot, project=None, archive="visible"):
    """Every word comes from `job_view`; this only pairs it with the Job's identity."""
    jobs = []
    if snapshot.document is None:
        return View()
    try:
        document = job_archive.select(project_views.select(snapshot.document or {}, project), archive)
    except ValueError as exc:
        return View(failure=str(exc))
    # The compact Work ID follows the Work into its Job: the snapshot's works
    # carry every assignment; Job identities remain in detail. Selection keys
    # are unchanged.
    works = {work.get("work_id"): work for work in document.get("works", [])}
    displays = {work.get("work_id"): work.get("display_id")
                for work in document.get("works", []) if isinstance(work, dict)}
    # 03L: one row per Job, its current Run; earlier Runs go into its detail.
    rows, earlier = job_archive.current_runs(document)
    for job in rows:
        seen = job_observation.job_view(document, job, fault_sentence=fault_sentence, labels=project_views.labels(document, job))
        held = next((stage.get("work_id") for stage in (job.get("stages") or ())
                     if isinstance(stage, dict)), None) or (job.get("host") or {}).get("work_id")
        if held in works:
            seen = dict(seen, **job_observation.closed_marks(works[held], job, seen))  # S5: one word once the Job closes and its Run settles
            seen = dict(seen, work_name=works[held].get("display_name"))  # 04R: the Job's name first, display id or not
            seen = dict(seen, work_labels=works[held].get("labels") or [])  # 05N: the Job's labels on its Run row and Details
        if displays.get(held):
            if works[held].get("status") == "open" and work_views.run_cancelled(job):
                # 03W/07F: the Job's PARKED is shown beside the Run's own word, never in its place.
                seen = dict(seen, job_state="PARKED", job_state_reason=work_views.PARKED_HINT)
            seen = dict(seen, work_display=displays[held], work_id=held, work_name=works[held].get("display_name"), work_alias=(works[held].get("capture") or {}).get("display_id"))
            if seen["phases"]:
                first, *rest = seen["phases"]
                facts = ["Full Job ID: " + held, "Run UUID: " + str(job.get("job_id")), "Name: " + str(seen.get("work_name") or job.get("display_name"))]
                if seen["headline_reason"]:
                    facts.append("Reason: " + seen["headline_reason"])
                if seen.get("job_state"):
                    facts.append("Job: " + seen["job_state"] + "; " + seen["job_state_reason"])
                seen["phases"] = [dict(first, facts=facts + first["facts"]), *rest]
        if earlier.get(job.get("job_id")):
            history = job_archive.earlier_line(earlier[job["job_id"]])
            seen = dict(seen, earlier_runs=[one.get("job_id") for one in earlier[job["job_id"]]])
            if seen["phases"]:
                first, *rest = seen["phases"]
                seen["phases"] = [dict(first, facts=[history] + job_observation.earlier_run_progress(earlier[job["job_id"]]) + first["facts"]), *rest]
        jobs.append((job.get("job_id"), seen, job))
    for work in work_views.backlog(document):
        jobs.append((work_views.identity(work), work_views.view(document, work), work))
    # S5: a selection follows its Job, never a Run: an earlier Run's key moves
    # to the Job's current row, and a Run now absent to its Job's backlog row.
    current = {old: job.get("job_id") for job in rows for old in (one.get("job_id") for one in earlier.get(job.get("job_id")) or ())}
    current.update((work['job_id'], work_views.identity(work)) for work in work_views.backlog(document) if work.get('job_id'))
    # 07D: an ended host Run of an open Job moves to that Job's own (PARKED) row.
    ended = {work.get('work_id'): work_views.identity(work) for work in work_views.backlog(document)
             if work.get('work_id') in job_archive.host_ended_open_jobs(document)}
    current.update((job.get('job_id'), ended[job_archive.run_work(job)]) for job in document.get('jobs', [])
                   if isinstance(job, dict) and job_archive.run_work(job) in ended)
    transitions = tuple((work_views.identity(work), current.get(work['job_id'], work['job_id'])) for work in document.get('works', []) if work.get('job_id')) \
        + tuple(current.items()) \
        + tuple((work_views.identity(works[job_archive.run_work(job)]), job.get('job_id')) for job in rows  # 07D: reopened -> its host Run row
                if (job.get('host') or {}).get('run') and job_archive.run_work(job) in works)
    return View(jobs=tuple(jobs), transitions=transitions, document=snapshot.document, observed_at=getattr(snapshot, "observed_at", None))


def job_identity(one):
    """07I: the Job a row shows, stable while its row key changes (a host Run
    opened or ended, another Run selected, an archive): its work id; a Run
    with no Job is its own identity."""
    key, seen, record = one
    if isinstance(key, tuple):
        return key[1]
    return job_archive.run_work(record) or seen.get("work_id") or key


def label_terms(expression):
    """098: the L filter's terms as (include, compiled pattern): each +include
    or -exclude term is a regular expression matched against the WHOLE label
    (`re.fullmatch`), so a plain word matches exactly as before. ValueError
    names the first invalid pattern."""
    terms = []
    for term in expression.split():
        include = not term.startswith('-')
        pattern = term[1:] if not include else term.lstrip('+')
        try:
            terms.append((include, re.compile(pattern)))
        except (re.error, OverflowError, RecursionError) as exc:   # review r1: `a{4294967296}` overflows
            raise ValueError("%r: %s" % (pattern, exc)) from None
    return terms


def label_line(expression):
    """098: the filter line. An invalid pattern's warning LEADS it (review r1:
    a long expression must not push it off a 60-column screen); the bad term
    and the parser's reason follow."""
    try:
        label_terms(expression)
    except ValueError as exc:
        return 'Labels: invalid regex, filtering nothing (L edit): ' + str(exc) + ' in ' + expression
    return 'Labels: ' + expression + ' (L edit)'


def label_view(view, expression):
    # 06Z: the Job's own labels, whatever row represents it (its backlog row,
    # its current worker Run or its open host Run) -- the labels the row shows.
    # 098: an invalid pattern filters nothing (`label_line` says so on the filter line).
    try:
        terms = label_terms(expression)
    except ValueError:
        return view
    def matches(one):
        labels = _row_labels(one[1], one[2])
        return all(any(pattern.fullmatch(label) for label in labels) == include for include, pattern in terms)
    return dataclasses.replace(view, jobs=tuple(one for one in view.jobs if matches(one))) if terms else view


def occurrences(text, query):
    return [(match.start(), match.start() + len(query)) for match in re.finditer('(?=' + re.escape(query) + ')', text, re.IGNORECASE)] if query else []


def search_hits(view, query):
    return [key for key, seen, record in view.jobs if (seen.get('kind') == 'work' or seen.get('work_id')) and any(
        occurrences(str(value), query) for value in (seen.get('work_name') or record.get('display_name', ''), record.get('work_id') or seen.get('work_id'), seen.get('work_display') or '', seen.get('work_alias') or (record.get('capture') or {}).get('display_id') or ''))]


# 04W: the `?` key's answer: what each row marker and cell means, then the keys.
# 058 (owner ruling 2026-12-16): the bottom bars carry keys only; every legend
# and state explanation lives here.
# 094: the `d` key leads, so it is read even on the smallest supported screen (60x8).
# 098 (review r1): the row legend's start, then the label filter and the page title, so 60x8 still shows the
# row marker and a 60x24 screen shows both whole.
HELP = ("d (in a Run's Details): show or hide every diagnostic of the phases; without it each phase shows its rounds in "
        "plain words (the implementer's report, the review's verdict and findings, whole). "
        "Row: > marks the selected row; Job ID; name; labels (whole labels in stored order, +N counts the rest; "
        "Details lists all); progress; tier; M manual (blank: automatic, or no Run); "
        "status (· its short reason). "
        "L labels: +include -exclude, each a regex matched against the whole label (regex, whole label): "
        "14\\..* every 14.x label, pc|drift either. "
        "Page title: the page's words | team and project (the instance catalog) | host (load: 1, 5 and 15 minute "
        "averages; mem: in use, MemTotal - MemAvailable, of the total) | version; a narrow terminal drops the host "
        "first, then shortens the version, then drops the team and project, never the page's words. "
        "An ID followed by '— not in the current snapshot' is a selected Job the latest reading no longer has. "
        + job_observation.PROGRESS_LEGEND + ". host/<phase>: a host Run and its open host phase. Blank progress: no phase started yet. "
        + job_observation.TIER_LEGEND + ". "
        "In a Run's Details, when any of the Job information (objective, progress status, labels) is off screen, "
        "↑ at the first phase scrolls it line by line and ↓ past its end returns to the phases. "
        "? marks a contradiction or damaged value. Keys:" + LIST_KEYS)


@dataclasses.dataclass(frozen=True)
class Command:
    """067: one `:` command. `COMMANDS` is THE ONE REGISTRY: dispatch
    (`command`), the `:help` page, `:help <cmd>` and Tab completion
    (`complete`) all read it, and a command without its purpose, usage, help
    text and examples cannot be constructed -- so none exists without help."""

    name: str
    purpose: str                # one line, as the `:help` page lists it
    usage: str                  # the whole command line with its operands
    help: str                   # what it does, in sentences
    examples: tuple             # ((command line, what it does), ...)
    run: object                 # (state, operands) -> state; read-only navigation
    page: object = None         # the screen it opens, for a plain page command
    topics: bool = False        # its one optional operand is a command name (Tab completes it)

    def __post_init__(self):
        def refuse(reason):
            raise ValueError("command " + repr(self.name) + " " + reason)
        if not (isinstance(self.name, str) and re.fullmatch(r"[a-z][a-z-]*", self.name)):
            refuse("needs a lower-case name")
        for field in ("purpose", "usage", "help"):
            value = getattr(self, field)
            if not (isinstance(value, str) and value.strip()):
                refuse("has no " + field)
        if "\n" in self.purpose:
            refuse("needs a one-line purpose")
        if self.usage.split()[0] != ":" + self.name:
            refuse("needs a usage starting with :" + self.name)
        if not self.examples:
            refuse("has no examples")
        for example in self.examples:
            if not (isinstance(example, tuple) and len(example) == 2 and all(isinstance(part, str) and part.strip() for part in example)
                    and example[0].split()[0] == ":" + self.name):
                refuse("needs each example as (a :" + self.name + " command line, what it does)")
        if not callable(self.run):
            refuse("has no dispatch")


EVERY_COMMAND = ":help lists every command"


class Answer(str):
    """067: one command-line answer: `said`, the operator's own text echoed
    back, what follows it, and the POINTER to the command that helps. It reads
    as the whole sentence; `lines` lays it out by DISPLAY CELLS and, when it
    does not fit, shortens the echo -- never the pointer."""

    def __new__(cls, said, echo, after, pointer):
        self = super().__new__(cls, said + echo + after + pointer)
        self.said, self.echo, self.after, self.pointer = said, echo, after, pointer
        return self

    def lines(self, limit, columns):
        """At most `limit` lines (at least one) of at most `columns` cells."""
        limit = max(1, limit)
        # The pointer stays in one piece on any screen as wide as it is.
        pointer = [self.pointer] if cells(self.pointer) + 2 <= columns else self.pointer.split(" ")

        def laid(echo):
            return _filled((self.said + echo + self.after).rstrip(" ").split(" ") + pointer, columns)
        whole = laid(self.echo)
        if len(whole) <= limit:
            return whole
        best, low, high = None, 0, len(self.echo) - 1
        while low <= high:
            kept = (low + high) // 2
            shown = laid(self.echo[:kept] + "…")
            if len(shown) <= limit:
                best, low = shown, kept + 1
            else:
                high = kept - 1
        # A screen too small even for the sentence keeps the pointer alone.
        return best or _filled(pointer, columns)[:limit]


def _usage(state, known):
    return dataclasses.replace(state, message=Answer("usage: " + known.usage + " — ", "", "", ":help " + known.name + " explains it"))


def _opens(screen):
    def run(state, operands, *, known):
        if operands:
            return _usage(state, known)
        return dataclasses.replace(state, screen=screen, workers_line=0, message="")
    return run


def _closest(word, limit=3):
    """The registered names nearest to `word`: those it abbreviates or
    extends, then the similar ones; never empty while a command exists."""
    import difflib
    names = list(COMMANDS)
    near = [name for name in names if word and (name.startswith(word) or word.startswith(name))]
    near += [name for name in difflib.get_close_matches(word, names, n=limit, cutoff=0.5) if name not in near]
    return (near or difflib.get_close_matches(word, names, n=limit, cutoff=0.0))[:limit]


def _help(state, operands, *, known):
    if len(operands) > 1:
        return _usage(state, known)
    topic = operands[0].lstrip(":") if operands else ""
    if topic and topic not in COMMANDS:
        return dataclasses.replace(state, message=Answer("no help for :", topic, " — closest: "
                                   + "  ".join(":" + name for name in _closest(topic)) + " — ", EVERY_COMMAND))
    # Asked again from the help page itself, Esc still returns to the screen
    # the first `:help` was opened from, and that screen's keys stay listed.
    origin = state.help_from if state.screen == HELP_PAGE else state.screen
    return dataclasses.replace(state, screen=HELP_PAGE, help_topic=topic, help_line=0, help_from=origin, message="")


def _registry(*commands):
    names = [one.name for one in commands]
    if len(set(names)) != len(names):
        raise ValueError("a command is registered twice: " + " ".join(sorted(name for name in set(names) if names.count(name) > 1)))
    return {one.name: one for one in commands}


COMMANDS = _registry(
    Command("help", "list every command, or explain one", ":help [command]",
            "Without a command, opens the help page: every command with its purpose, then the single-key bindings of the "
            "screen :help was opened from. With a command name, shows that command's usage, what it does and examples. "
            "↑↓, PgUp/PgDn and Home/End scroll the page; Esc returns to the screen it was opened from. "
            "On the command line, Tab completes a command name.",
            ((":help", "list every command and the keys of the screen you are on"),
             (":help workers", "explain the :workers command")),
            _help, topics=True),
    Command("jobs", "open the Job list", ":jobs",
            "Opens the Job list from any screen. The selected Job, the search and the label, project and archive filters stay as they were.",
            ((":jobs", "return to the Job list from the workers page, the help page or a Job's Details"),),
            _opens(LIST), page=LIST),
    Command("workers", "open the workers page", ":workers",
            "Opens the workers page from any screen: every published worker with its role, provider, profile, state, the time "
            "in that state and the Job it is bound to, read from the same snapshot as the Job list. "
            "↑↓, PgUp/PgDn and Home/End scroll it; Esc returns to the Job list.",
            ((":workers", "see which workers are busy, idle, held, locked or paused"),),
            _opens(WORKERS), page=WORKERS),
)

# 03T: the page each plain page command opens, read from the registry.
PAGES = {one.name: one.page for one in COMMANDS.values() if one.page is not None}


def command(state, text):
    """One committed `:` command, dispatched through `COMMANDS`. The first
    word names the command and the rest are its operands; an unknown word
    answers with where every command is listed; a blank commit does nothing.
    """
    words = text.split()
    if not words:
        return state
    known = COMMANDS.get(words[0])
    if known is None:
        return dataclasses.replace(state, message=Answer("unknown command :", words[0], " — ", EVERY_COMMAND))
    return known.run(state, words[1:], known=known)


def complete(draft):
    """067: Tab on the command line. Returns (the draft completed as far as
    the registry decides it, one line to show above it): a single match is
    completed and its purpose shown; several are completed to their common
    prefix and named; none says so. The operand of a command that takes a
    command name (`:help`) completes the same way."""
    head, gap, rest = draft.lstrip().partition(" ")
    before, prefix = "", head
    if gap:
        known, words = COMMANDS.get(head), rest.split()
        if known is None:
            return draft, Answer("unknown command :", head, " — ", EVERY_COMMAND)
        if not known.topics or len(words) > 1 or (words and rest != rest.rstrip()):
            return draft, "usage: " + known.usage
        before, prefix = head + " ", (words[0].lstrip(":") if words else "")
    matches = [name for name in COMMANDS if name.startswith(prefix)]
    if not matches:
        return draft, Answer("no command starts with :", prefix, " — ", EVERY_COMMAND)
    if len(matches) == 1:
        known = COMMANDS[matches[0]]
        return before + known.name + (" " if known.topics and not gap else ""), known.usage + " — " + known.purpose
    return before + os.path.commonprefix(matches), "  ".join(":" + name for name in matches)


def _table(rows, columns):
    """Two columns: the first as wide as its widest cell, the second wrapped
    beneath itself; on a screen too narrow for two, the second goes under the
    first. Nothing is cut."""
    width = max((len(left) for left, _ in rows), default=0)
    beside = width + 5 + 20 <= columns
    lines = []
    for left, said in rows:
        lead = "  " + left.ljust(width) + "   " if beside else "    "
        if not beside:
            lines.extend(_filled(left.split(" "), columns, "  "))
        lines.extend(textwrap.wrap(said, width=max(len(lead) + 1, columns), initial_indent=lead,
                                   subsequent_indent=" " * len(lead), break_on_hyphens=False))
    return lines


def _help_lines(state, columns):
    """067: the help page's COMPLETE lines, every word from `COMMANDS` and
    `BINDINGS`. The keys (`step`) and the paint (`frame`) both read this one
    list. With a topic: that command's usage, what it does and examples.
    Without: every command with its purpose, then the single-key bindings of
    the screen `:help` was opened from."""
    def wrapped(text, indent=""):
        return textwrap.wrap(text, width=max(len(indent) + 1, columns), initial_indent=indent, subsequent_indent=indent, break_on_hyphens=False)
    known = COMMANDS.get(state.help_topic)
    if known is not None:
        return (wrapped(":" + known.name + " — " + known.purpose) + [""] + wrapped("Usage: " + known.usage) + [""] + wrapped(known.help)
                + ["", "Examples"] + _table(known.examples, columns) + [""] + wrapped(EVERY_COMMAND + "."))
    origin = state.help_from if state.help_from in BINDINGS else LIST
    return (wrapped("Commands — type : and a command; Tab completes, Enter runs, Esc cancels")
            + _table([(one.usage, one.purpose) for one in COMMANDS.values()], columns)
            + wrapped(":help <command> explains one command: its usage, what it does and examples.", "  ")
            + [""] + wrapped("Keys on " + SCREEN_NAMES[origin] + " (where :help was opened)") + _table(BINDINGS[origin], columns)
            + (wrapped(NO_RUN_NOTE, "  ") if origin == DETAIL else [])
            + [""] + wrapped("Keys on every screen") + _table(EVERYWHERE, columns))


def _help_height(rows, spare):
    """The help page's body rows: beneath its title, the freshness line (when
    there is one: `spare` is 0) and a blank, above the key bar. A terminal
    below MIN_ROWS gives all but the bar to the body."""
    return rows - 4 + spare if rows >= MIN_ROWS else max(1, rows - 1)


def _version_rungs(line):
    """The version line, then shorter WHOLE forms of it: the commit's detail goes
    first (`, dirty`), then the commit, and the version number goes last.

        baton 12.<release>.<patch> (3c0dd082, dirty)
        baton 12.<release>.<patch> (3c0dd082)
        baton 12.<release>.<patch>
    """
    head, _, rest = line.partition(" (")
    rungs = [line]
    if rest and "," in rest:
        rungs.append(head + " (" + rest.split(",", 1)[0] + ")")
    if rest:
        rungs.append(head)
    return rungs


def _meminfo():
    with open("/proc/meminfo", encoding="ascii") as held:
        return held.read()


# 098: what an unreadable host source raises; its piece is omitted, never the paint failed.
_UNREADABLE = (OSError, ValueError, LookupError, TypeError, ArithmeticError, AttributeError)


def host_forms(load=os.getloadavg, meminfo=_meminfo):
    """098 (owner 2026-12-22): the host part of every page title, longest
    first -- "load 3.42 2.10 1.88 · mem 41% (26/64 GB)", then
    "load 3.42 · mem 41%" -- from `os.getloadavg()` and /proc/meminfo
    (MemTotal - MemAvailable): no child process, no Docker. An unreadable source
    omits its piece; both unreadable: () and no host part."""
    full, short = [], []
    try:
        one, five, fifteen = load()
        full.append("load %.2f %.2f %.2f" % (one, five, fifteen))
        short.append("load %.2f" % one)
    except _UNREADABLE:
        pass
    try:
        fields = {}
        for line in meminfo().splitlines():
            name, _, rest = line.partition(":")
            if rest.split() and rest.split()[0].isdigit():
                fields[name.strip()] = int(rest.split()[0])
        total, used = fields["MemTotal"], fields["MemTotal"] - fields["MemAvailable"]
        percent = round(100 * used / total)
        full.append("mem %d%% (%d/%d GB)" % (percent, round(used / 1048576), round(total / 1048576)))
        short.append("mem %d%%" % percent)
    except _UNREADABLE:
        pass
    return (" · ".join(full), " · ".join(short)) if full else ()


def site_forms(document):
    """098 (owner 2026-12-22: one instance serves one team and one project):
    the team and project every page title names, longest first -- "team T ·
    project P", then "T · P" -- from the snapshot's instance catalog
    (`project_catalog`: the authority's catalog_teams / catalog_projects),
    never a Job's binding. No readable catalog: ()."""
    catalog = (document or {}).get("project_catalog") if isinstance(document, dict) else None
    if not isinstance(catalog, dict) or catalog.get("state") != "available":
        return ()
    def names(rows):
        # Review r1: a malformed list names nothing, and a name is one terminal-safe line.
        return ", ".join(dict.fromkeys(job_observation.visible_line(row["display_name"]) for row in (rows if isinstance(rows, list) else ())
                                       if isinstance(row, dict) and isinstance(row.get("display_name"), str) and row["display_name"].strip()))
    team, project = names(catalog.get("teams")), names(catalog.get("projects"))
    full = [("team " + team) if team else "", ("project " + project) if project else ""]
    if not any(full):
        return ()
    return (" · ".join(one for one in full if one), " · ".join(one for one in (team, project) if one))


def _title_tails(state):
    """098: what follows the page's own words, in the order they are tried:
    the team and project, the host and the version, each whole. The host
    shortens and goes first, then the version shortens (`_version_rungs`),
    then the team and project shorten and go, then the version goes."""
    site, host = list(state.site), list(state.host)
    version = _version_rungs(state.version) if state.version else []
    first = site[0] if site else None
    last = version[-1] if version else None
    tails = [(first, one, version[0] if version else None) for one in host + [None]]
    tails += [(first, None, one) for one in version[1:]]
    tails += [(one, None, last) for one in site[1:] + [None]]
    tails.append((None, None, None))
    return [" | ".join(one for one in tail if one) for tail in tails]


def _titled(state, title, columns):
    """07J: EVERY page title ends with what `--version` prints (read once at
    start); 098: before it, the instance's team and project (`State.site`) and
    the host's load and memory (`State.host`). THE PAGE'S OWN TITLE IS NEVER
    CUT FOR THEM (V3): they are added only in whole forms that fit, tried in
    `_title_tails`' order, else not at all. A title longer than the terminal
    is cut. A pure test that read none of them paints the title alone.
    MEASURED IN DISPLAY CELLS (`cells`), as `paint` fits each line: a wide
    character takes two, so a title is never fitted by characters and then
    cut by cells."""
    for tail in _title_tails(state):
        line = title + (" | " + tail if tail else "")
        if cells(line) <= columns:
            return line
    return fit_cells(title, max(0, columns - 1)) + "…"


def tab_bar(screen):
    """083: `[Jobs][Workers][Help]` from `VIEWS`, and the (start, end) cells
    of `screen`'s tab in it (() when `screen` is not a view)."""
    bar, span = "", ()
    for name, view in VIEWS:
        span = (len(bar), len(bar) + len(name) + 2) if view == screen else span
        bar += "[" + name + "]"
    return bar, span


def _view_title(state, screen, title, columns):
    """083: a view's title: the tab bar, then the view's own words (its
    counts), then the version line (`_titled`); no fixed product prefix --
    the version line names the instance, release and commit. `title` may be
    a tuple of forms, longest first: the first that fits is used."""
    bar = tab_bar(screen)[0]
    forms = [bar + ("  " + one if one else "") for one in (title if isinstance(title, tuple) else (title,))]
    return _titled(state, next((one for one in forms if cells(one) <= columns), forms[-1]), columns)


def _with_tab(painted):
    """083: the frame, marking its current view's tab when its title row
    starts with the whole tab bar (a detail, a thread or a too-small screen
    carries none)."""
    bar, span = tab_bar(painted.state.screen if painted.state is not None else None)
    if span and painted.lines and painted.lines[0].startswith(bar):
        return dataclasses.replace(painted, tab=span)
    return painted


def _help_frame(state, saying, rows, columns):
    """067: the help page. It needs no snapshot, no Job and no usable filter,
    so it is painted in every state and at every size."""
    title = ":" + state.help_topic if state.help_topic else "commands and keys"
    head = [_view_title(state, HELP_PAGE, title, columns)] + saying + [""] if rows >= MIN_ROWS else []
    details = _help_lines(state, columns)
    height = _help_height(rows, 1 - len(saying))     # 08D review r2: each notice under the title takes a row
    top = max(0, min(state.help_line, len(details) - height))
    state = dataclasses.replace(state, help_line=top)
    return _composed(head + details[top:top + height], HELP_KEYS, state, rows, columns)


def _bottom(state, keys, rows, columns):
    """The bottom row(s). 03T: the vi-style command line and its answers own
    them while they are in play; the ordinary key hints return with any key. A
    long answer (the `?` help) wraps upward over the body rather than cut."""
    def said(limit):
        if isinstance(state.message, Answer):
            return state.message.lines(limit, columns)
        return textwrap.wrap(state.message, max(1, columns))[:limit]
    if state.editing == "command":
        # 067: Tab's answer (the candidates, or the completed command's purpose) sits above the line being typed.
        line = ":" + state.draft
        line = line if cells(line) <= columns else fit_cells(line, columns - 1) + "…"
        return (said(rows - 1) if state.message and rows > 1 else []) + [line]
    if state.message:
        return said(max(1, rows - 1)) or [""]
    return [_cut(keys, columns)]


def _composed(lines, keys, state, rows, columns):
    """A screen with no selected row: its lines, then the bottom row(s)."""
    bottom = _bottom(state, keys, rows, columns)
    lines = list(lines)[:max(0, rows - len(bottom))]
    return Frame(tuple(lines + [""] * (rows - len(bottom) - len(lines)) + bottom), None, state)


def _entries(present, selected, at):
    """The rows of one screen: the present identities, plus the selected one
    where it last sat when the snapshot no longer has it."""
    rows = list(present)
    if selected is not None and selected not in rows:
        rows.insert(max(0, min(at, len(rows))), selected)
    return rows


def settle(state, view):
    """After a refresh: the same identities stay selected, wherever they now sit."""
    if view.failure:
        return state
    ids = view.ids()
    job_id, job_at = state.job_id, state.job_at
    if job_id not in ids:
        linked = dict(view.transitions).get(job_id)
        if linked in ids:
            job_id = linked
            state = dataclasses.replace(state, stage_id=None, stage_top=0, stage_line=0, info=False, info_line=0)
    if job_id is None and ids:
        job_id = ids[0]
    if job_id in ids:
        job_at = ids.index(job_id)
    stage_id, stage_at = state.stage_id, state.stage_at
    if state.screen == DETAIL:
        stages = view.stages(job_id)
        if stage_id is None and stages:
            stage_id = stages[0]
        if stage_id in stages:
            stage_at = stages.index(stage_id)
    stage_line = state.stage_line if isinstance(job_id, tuple) or (stage_id == state.stage_id and stage_id in view.stages(job_id)) else 0
    return dataclasses.replace(state, job_id=job_id, job_at=job_at, stage_id=stage_id,
                               stage_at=stage_at, stage_line=stage_line)


def _moved(present, selected, at, key, page):
    """The identity `key` moves to. Stops at the first and last row; a selected
    identity that vanished gives way to a neighbour that is really there."""
    rows = _entries(present, selected, at)
    if not rows:
        return selected, at
    here = rows.index(selected) if selected in rows else 0
    there = {"up": here - 1, "down": here + 1, "pgup": here - page,
             "pgdn": here + page, "home": 0, "end": len(rows) - 1}[key]
    there = max(0, min(there, len(rows) - 1))
    if rows[there] not in present and present:
        # Only the vanished row itself can be absent, and it was selected:
        # the nearest row that exists takes its place.
        beside = [index for index in range(len(rows)) if rows[index] in present]
        there = min(beside, key=lambda index: (abs(index - there), index))
    chosen = rows[there]
    return chosen, (present.index(chosen) if chosen in present else at)


def _hidden(state, view, rows, columns=None, spare=0):
    """How many lines of the selected phase do not fit beneath its own first
    line on a screen of `rows`; 0 when it fits or the size is not known."""
    held = view.job(state.job_id)
    if rows is None or held is None:
        return 0
    phase = next((one for one in held[1]["phases"] if one["stage_id"] == state.stage_id), None)
    if phase is None:
        return 0
    head = (5 if held[1]["headline_reason"] else 4) - spare
    labels, label_width = _phase_labels({one["stage_id"]: one for one in held[1]["phases"]}, state.job_id)
    block = _details_block(state, view, held, phase, True, columns or (1 << 20), label=labels[phase["stage_id"]], label_width=label_width)
    return max(0, len(block) - (rows - head - 1))


def _info_hidden(state, view, rows, columns=None, spare=0):
    """05N: how many lines of the Run detail's Job information block do not
    fit on a screen of `rows` -- the same lines `frame` paints; 0 when the
    block fits or the size is not known."""
    held = view.job(state.job_id)
    if rows is None or held is None:
        return 0
    head = (5 if held[1]["headline_reason"] else 4) - spare
    return max(0, len(_information(view, held, columns or (1 << 20))) - (rows - head - 1))


def step(state, key, view, *, page=10, rows=None, columns=None, spare=0):
    """One key. Unknown keys, and keys with nowhere to go, change nothing.

    `read` is not handled here: a read is the session's act, not a movement.
    `rows` is the screen height; with it, a selected phase taller than the
    screen is moved through line by line before the selection leaves it.
    `spare` is 1 while the snapshot is fresh (05I): no freshness line is
    painted, so every body has one more row. 08D: one less while the
    instance's team notice (`State.retired`) takes a row under the title.
    """
    state = settle(state, view)
    if state.screen == LIST and key == "search":
        return dataclasses.replace(state, editing="search", draft=state.query)
    if state.screen == LIST and key == "labels":
        return dataclasses.replace(state, editing="labels", draft=state.labels)
    if state.screen == LIST and key == "back" and state.query:
        return dataclasses.replace(state, query="")
    if key == "quit":
        return dataclasses.replace(state, quit=True)
    ids = view.ids()
    if state.screen == LIST:
        if key in ("up", "down", "pgup", "pgdn", "home", "end"):
            job_id, job_at = _moved(ids, state.job_id, state.job_at, key, max(1, page))
            return dataclasses.replace(state, job_id=job_id, job_at=job_at)
        if state.query and key in ('next', 'filter'):
            hits = search_hits(view, state.query)
            if not hits:
                return state
            here = ids.index(state.job_id) if state.job_id in ids else state.job_at
            candidates = [identity for identity in hits if (ids.index(identity) > here if key == 'next' else ids.index(identity) < here)]
            chosen = (candidates[0] if candidates else hits[0]) if key == 'next' else (candidates[-1] if candidates else hits[-1])
            return dataclasses.replace(state, job_id=chosen, job_at=ids.index(chosen))
        if key == "open" and state.job_id is not None:
            return settle(dataclasses.replace(state, screen=DETAIL, stage_id=None,
                                              stage_at=0, stage_top=0, info=False, info_line=0), view)
        return state
    if state.screen == THREAD:
        if key == "back":
            return dataclasses.replace(state, screen=DETAIL)
        if key in ("up", "down", "pgup", "pgdn", "home", "end"):
            limit = max(0, len(_thread_lines(view, columns or 80)) - max(1, (rows or 8) - 4 + spare))
            line = {"up": state.thread_line - 1, "down": state.thread_line + 1,
                    "pgup": state.thread_line - page, "pgdn": state.thread_line + page,
                    "home": 0, "end": limit}[key]
            return dataclasses.replace(state, thread_line=max(0, min(limit, line)))
        return state
    if state.screen == HELP_PAGE:
        if key == "back":
            # 067: Esc returns to the screen `:help` was opened from.
            return dataclasses.replace(state, screen=state.help_from if state.help_from in BINDINGS else LIST, help_line=0)
        if key in ("up", "down", "pgup", "pgdn", "home", "end"):
            limit = max(0, len(_help_lines(state, columns or 80)) - _help_height(rows or MIN_ROWS, spare))
            line = {"up": state.help_line - 1, "down": state.help_line + 1,
                    "pgup": state.help_line - page, "pgdn": state.help_line + page,
                    "home": 0, "end": limit}[key]
            return dataclasses.replace(state, help_line=max(0, min(limit, line)))
        return state
    if state.screen == WORKERS:
        if key == "back":
            return dataclasses.replace(state, screen=LIST)
        if key in ("up", "down", "pgup", "pgdn", "home", "end"):
            # The paint clamps to the page's own content, exactly as THREAD
            # does; `end` asks for the last window and lets the clamp decide.
            line = {"up": state.workers_line - 1, "down": state.workers_line + 1,
                    "pgup": state.workers_line - page, "pgdn": state.workers_line + page,
                    "home": 0, "end": 1 << 20}[key]
            return dataclasses.replace(state, workers_line=max(0, line))
        return state
    if key == "inbox" and view.job(state.job_id) is not None and not isinstance(state.job_id, tuple):
        return dataclasses.replace(state, screen=THREAD, thread_line=0)
    if key == "diagnostics":
        # 094: the same phase stays selected; its lines start again from the top.
        return dataclasses.replace(state, diagnostics=not state.diagnostics, stage_line=0)
    if key == "back":
        return dataclasses.replace(state, screen=LIST, stage_id=None, stage_at=0, stage_top=0, info=False, info_line=0)
    if key in ("up", "down", "pgup", "pgdn", "home", "end"):
        held = view.job(state.job_id)
        if held and held[1].get('kind') == 'work':
            # 05N review r4: the limit counts the lines the paint shows -- the
            # inserted status and labels included -- so End reaches the last one.
            limit = max(0, len(_work_details(view, held, columns or (1 << 20))) - ((rows or 8) - 3 + spare))
            line = {'up': state.stage_line - 1, 'down': state.stage_line + 1,
                    'pgup': state.stage_line - page, 'pgdn': state.stage_line + page,
                    'home': 0, 'end': limit}[key]
            return dataclasses.replace(state, stage_line=max(0, min(limit, line)))
        # The phase rows as painted: the present phases plus the selected one
        # the snapshot no longer has (its ABSENT row stays a row; review r5).
        stages = _entries(view.stages(state.job_id), state.stage_id, state.stage_at)
        if held and (state.info or not stages):
            # 05N review r4: THE JOB INFORMATION BLOCK HOLDS THE KEYS. It
            # scrolls line by line on its own, whatever the phases' height;
            # past its last window the keys go back to the phases.
            limit = _info_hidden(state, view, rows, columns, spare)
            at = max(0, min(state.info_line, limit))
            if stages and key in ("down", "pgdn") and at >= limit:
                return dataclasses.replace(state, info=False, info_line=0)
            line = {"up": at - 1, "down": at + 1, "pgup": at - max(1, page), "pgdn": at + max(1, page),
                    "home": 0, "end": limit}[key]
            return dataclasses.replace(state, info=True, info_line=max(0, min(limit, line)))
        hidden = _hidden(state, view, rows, columns, spare)
        line = min(state.stage_line, hidden)
        # WITHIN THE SELECTED PHASE FIRST. Its identity stays selected while its
        # lines move; only at its last (or first) line does the key leave it.
        if key in ("down", "pgdn") and line < hidden:
            return dataclasses.replace(state, stage_line=min(hidden, line + (1 if key == "down" else max(1, page))))
        if key in ("up", "pgup") and line > 0:
            return dataclasses.replace(state, stage_line=max(0, line - (1 if key == "up" else max(1, page))))
        stage_id, stage_at = _moved(view.stages(state.job_id), state.stage_id,
                                    state.stage_at, key, max(1, page))
        if held and rows is not None and key in ("up", "pgup") and stage_id == state.stage_id and (
                state.stage_top or hidden or _info_hidden(state, view, rows, columns, spare)):
            # 05N review r4: above the first phase is the Job information
            # block. When any of it is off screen (the window has moved down,
            # the phase is taller than the screen, or the block is) the keys
            # enter it at its last window and scroll it; when it is all in
            # sight, Up at the first phase stays the no-op it was.
            return dataclasses.replace(state, info=True, info_line=_info_hidden(state, view, rows, columns, spare))
        moved = dataclasses.replace(state, stage_id=stage_id, stage_at=stage_at, stage_line=0)
        if key == "end" or (key in ("up", "pgup") and stage_id != state.stage_id):
            # Arriving from below, or by End, shows the phase's last lines.
            moved = dataclasses.replace(moved, stage_line=_hidden(moved, view, rows, spare=spare))
        elif key == "home" or stage_id != state.stage_id:
            moved = dataclasses.replace(moved, stage_line=0)
        else:
            moved = dataclasses.replace(moved, stage_line=line)
        return moved
    return state


def _age(seconds):
    if seconds is None:
        return "an unknown time"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return str(seconds) + "s"
    if seconds < 3600:
        return "%dm%02ds" % divmod(seconds, 60)
    return "%dh%02dm" % divmod(seconds // 60, 60)


def _cut(text, columns):
    """One fact per line: a long line is cut with an ellipsis, never wrapped."""
    text = str(text).replace("\n", " ")
    return text if len(text) <= columns else text[:max(0, columns - 1)] + "…"


# job_status labels a read it does itself because no publisher runs with this prefix.
DOWN_PUBLISHER_ORIGIN = "in-process read"


def banner(snapshot, now, wall_now):
    """How old this reading is, only when that is news: "" while the snapshot is
    fresh (05I), else the STALE / DISCONNECTED / not-read-yet line with (048)
    where it came from when that explains it."""
    said = _freshness(snapshot, now, wall_now)
    if not said:
        # A down publisher is abnormal like STALE: its note shows even while fresh.
        origin = str(snapshot.origin or "")
        return origin if origin.startswith(DOWN_PUBLISHER_ORIGIN) else ""
    return said if not snapshot.origin else said + "; " + str(snapshot.origin)


def _freshness(snapshot, now, wall_now):
    if snapshot.document is None:
        if snapshot.failure in (None, "not read yet"):
            return "not read yet"
        return "not read yet: " + str(snapshot.failure)
    observed = str(snapshot.observed_at or job_viewer.UNKNOWN)
    if not snapshot.connected:
        # The ages first: a long cause is what gets cut on a narrow terminal.
        return ("!! DISCONNECTED last read " + _age(snapshot.age_seconds(now)) + " ago; observed "
                + observed + "; " + str(snapshot.failure or "the last read failed"))
    age = snapshot.observation_age(wall_now)
    if snapshot.stale(now, wall_now=wall_now):
        return "!! STALE observed " + _age(age) + " ago; observed " + observed
    return ""


def _window(blocks, selected, top, height):
    """Lay blocks of lines out in `height` rows, keeping the selected block whole
    and on screen; the offset moves only when it has to."""
    lines, owner, first, last = [], [], None, None
    for index, block in enumerate(blocks):
        if index == selected:
            first, last = len(lines), len(lines) + len(block) - 1
        for line in block:
            lines.append(line)
            owner.append(index)
    top = max(0, min(top, max(0, len(lines) - height)))
    if first is not None:
        if first < top:
            top = first
        elif last >= top + height:
            top = max(first - max(0, height - (last - first + 1)), last - height + 1)
            top = min(top, first)
    shown = lines[top:top + height]
    return shown, (first - top if first is not None and top <= first < top + height else None), top


def _row_prefix(job_id, display):
    return display or ("" if isinstance(job_id, tuple) else str(job_id)[:3])


def _row_name(seen, record):
    """The name a list row shows: the Work's, the Job's display name, else its derived name."""
    name = seen.get("work_name") or record.get("display_name")
    return name if isinstance(name, str) and name.strip() else seen["job_name"]


def _list_columns(view, columns, prefix_width):
    """Size the name column around the displayed IDs and statuses.

    04N: the Run's counts are a column of their own just before the status,
    which stays the row's last field; they are paid for by cutting the name.
    098 (owner 2026-12-22, one instance serves one team): no project | team
    cell; the page title names them once. Only a row that still does not fit
    wraps, keeping its state words whole. Returns (name, counts).
    """
    rows = [one[1] for one in view.jobs]
    status = max((len(job_observation.index_status(record, seen)[0]) + (3 + len(job_observation.index_reason(seen)) if job_observation.index_reason(seen) else 0) for _, seen, record in view.jobs), default=0)
    counts = max((len(one.get("progress", "")) for one in rows), default=0)
    # Selection marker (2), gap after the IDs (1), the gap after the name (2)
    # and the manual marker with its gap (2); the counts and their gap. The
    # status is never what is cut: the name goes down to one character.
    return max(1, columns - prefix_width - 7 - status - (counts + 2 if counts else 0)), counts


def _list_layout(view, columns):
    """The index's column widths, shared by its rows and its header:
    (prefixes, prefix, name, progress, tier, labels).

    05C: the TIER column sits after the progress column; it is as wide as its
    widest cell and at least its title, and is paid for exactly as the
    progress column is, from the name. A view whose rows carry no tier cell
    (parked Jobs only) drops it."""
    prefixes = {key: _row_prefix(key, seen.get("work_display")) for key, seen, _ in view.jobs}
    prefix_width = max(3, max(map(len, prefixes.values()), default=0))
    tier = max((len(seen.get("tier") or "") for _, seen, _ in view.jobs), default=0)
    tier = max(tier, len(COLUMN_TITLES["tier"][0])) if tier else 0
    name, progress = _list_columns(view, columns - (tier + 2 if tier else 0), prefix_width)
    # 05N (owner 2026-12-16): the LABELS cell after the name, paid for from the
    # name's share alone: as wide as its widest cell, at most a quarter of the
    # row (at least 8). The cell always has room for the whole "+N" of its
    # row's count. No row with labels: no column.
    rows = [_row_labels(seen, record) for _, seen, record in view.jobs]
    wanted = max((len(" ".join(one)) for one in rows), default=0)
    count = max((len("+%d" % len(one)) for one in rows if len(one) > 1), default=0)
    labels = max(count, min(wanted, max(LABELS_MIN, columns // 4))) if wanted else 0
    # THE TITLE KEEPS NAME_KEPT COLUMNS, UNCONDITIONALLY (review r3): its first
    # character and its "…" stay whatever the labels, a long status (a host
    # note) or the terminal take, so every row still names its Job; a row
    # that then does not fit wraps, exactly as a long status always has.
    name = max(NAME_KEPT, name - labels - 2 if labels else name)
    return (prefixes, prefix_width, name, progress, tier, labels)


# 05D (owner, 2026-12-16): the index's column titles, each a short idea of
# the column and never its explanation (meanings stay in `?` help). Every
# column lists its titles longest first; the header shows the first that fits
# the column's width this frame, else the first letters of the shortest. A
# column the layout drops (no progress cell on any row) drops its title too.
# 05C: the TIER column. 098: no PROJECT or TEAM column (the page title names them).
COLUMN_TITLES = {"id": ("ID",), "name": ("JOB",), "labels": ("LABELS", "LBL", "L"),
                 "progress": ("P/A/R", "PAR"), "tier": ("TIER", "T"),
                 "control": ("M",), "status": ("STATE",), "phase": ("PHASE",)}
RULE = "-"
LABELS_MIN = 8
NAME_KEPT = 2


def _row_labels(seen, record):
    """The Job's live labels in stored order (what the L filter matches): its
    Job's when the row is a Run of a known Job, else the record's own."""
    labels = seen["work_labels"] if "work_labels" in seen else (record.get("labels") or ())
    return [one for one in labels if isinstance(one, str) and one] if isinstance(labels, (list, tuple)) else []


def _labels_cell(labels, width):
    """05N: as many WHOLE labels as fit with the complete "+N" for the rest;
    when no whole label fits beside the count, "+N" counts them all. Only a
    lone label wider than the cell is cut, with "…". All labels or a count of
    the hidden ones, never a silent subset."""
    count = len(labels)
    if not count or width <= 0:
        return ""
    if count == 1:
        return _cut(labels[0], width)
    for shown in range(count, 0, -1):
        text = " ".join(labels[:shown]) + (" +%d" % (count - shown) if shown < count else "")
        if len(text) <= width:
            return text
    return "+%d" % count


def _title(column, width):
    titles = COLUMN_TITLES[column]
    return next((one for one in titles if len(one) <= width), titles[-1][:max(0, width)])


def _list_header(view, columns):
    """The index's pinned header line and the rule beneath it, aligned with
    `_list_blocks`' rows at this width."""
    _, prefix_width, name_width, progress_width, tier_width, labels_width = _list_layout(view, columns)
    line = ("  " + _title("id", prefix_width).ljust(prefix_width) + " "
            + _title("name", name_width).ljust(name_width) + "  "
            + (_title("labels", labels_width).ljust(labels_width) + "  " if labels_width else "")
            + (_title("progress", progress_width).ljust(progress_width) + "  " if progress_width else "")
            + (_title("tier", tier_width).ljust(tier_width) + "  " if tier_width else "")
            + _title("control", 1) + " " + _title("status", columns))
    return [_cut(line, columns), RULE * columns]


def _list_blocks(state, view, columns):
    blocks, selected, highlights = [], None, []
    line_at = 0
    present = {one[0]: one for one in view.jobs}
    prefixes, prefix_width, name_width, progress_width, tier_width, labels_width = _list_layout(view, columns)
    for index, job_id in enumerate(_entries(view.ids(), state.job_id, state.job_at)):
        mark = "> " if job_id == state.job_id else "  "
        if job_id == state.job_id:
            selected = index
        held = present.get(job_id)
        # Display references never replace full selection and lookup identities.
        prefix = prefixes[job_id] if held else _row_prefix(job_id, None)
        mark += prefix.ljust(prefix_width) + " "
        if held is None:
            blocks.append([_cut(mark + str(job_id) + ABSENT, columns)])
            line_at += 1
            continue
        seen = held[1]
        headline, reason = job_observation.index_status(held[2], seen)
        if seen.get("kind") != "work":
            headline = job_observation.tui_job_headline(headline)
            short_reason = job_observation.index_reason(seen)
            if short_reason:
                headline += " · " + short_reason
        name = _row_name(seen, held[2])
        shown_name = _cut(name, name_width)
        progress = seen.get("progress", "")
        labelled = (_labels_cell(_row_labels(seen, held[2]), labels_width).ljust(labels_width) + "  ") if labels_width else ""
        front = (mark + shown_name.ljust(name_width) + "  " + labelled
                 + progress.ljust(progress_width) + ("  " if progress_width else "")
                 + ((seen.get("tier") or "").ljust(tier_width) + "  " if tier_width else "")
                 + job_observation.control_indicator(held[2]) + " ")
        # The status stays the row's last field. A row that fits is one line,
        # exactly as laid out; one that does not wraps rather than cut its
        # state words, as part of the same selectable row.
        line = front + headline
        block = [line] if len(line) <= columns else (textwrap.wrap(line, width=columns, subsequent_indent="    ", replace_whitespace=False, drop_whitespace=True, break_on_hyphens=False) or [""])
        highlights.extend((line_at, len(mark) + start, len(mark) + end)
                          for start, end in occurrences(shown_name, state.query))
        highlights.extend((line_at, 2 + start, 2 + end)
                          for start, end in occurrences(prefix, state.query))
        blocks.append(block)
        line_at += len(block)
    return blocks, selected, highlights


def _phase_label(phase, job_id):
    # Workflow phase naming (verify-001): the TEMPLATE'S own phase name leads
    # when the shared model carries one ("Design review", "Code
    # implementation"); a Run without a registered template keeps its
    # role-derived label, honestly marked "(role)". The raw role stays the
    # command identity and is not repeated when the name already spells it.
    label = phase.get("phase_label")
    if isinstance(label, str) and label:
        return label
    role = str(phase["role"])
    name = phase.get("stage_id")
    if isinstance(name, str):
        if isinstance(job_id, str) and name.startswith(job_id + "/"):
            name = name[len(job_id) + 1:]
        if name and name != "unknown" and name != role:
            return name + " · " + role
    return role


def _phase_labels(phases, job_id):
    """`({stage_id: label}, label_width)`: every phase row's label and the width they share -- one answer for the
    rows `frame` paints and the lines `_hidden` measures."""
    labels = {stage_id: _phase_label(phase, job_id) for stage_id, phase in phases.items()}
    named = any(labels[stage_id] != str(phase["role"]) for stage_id, phase in phases.items())
    return labels, (max(15, max(map(len, labels.values()), default=0)) if named else 15)


def _phase_block(phase, chosen, columns, *, label=None, label_width=15):
    mark = "> " if chosen else "  "
    block = [_cut(mark + (str(phase["role"]) if label is None else label).ljust(label_width) + " " + str(phase["row_position"]), columns)]
    if phase["reason"]:
        block.append(_cut("      " + str(phase["reason"]), columns))
    if not chosen:
        return block
    if phase["attempt_count"]:
        block.append(_cut("      attempt " + str(phase["episode"]) + " " + str(phase["attempt_id"])
                          + (" · admitted" if phase["admission"] == "admitted" else ""), columns))
    for attempt in phase.get("attempts", []):
        # W102482 (00A): every attempt of the phase, not only the current one,
        # with its own recorded causes exactly as the shared model composed
        # them; an attempt without the member has nothing recorded to show.
        if attempt.get("causes"):
            ending = ("" if attempt.get("live")
                      else " — ending " + str(attempt["ending"]) + " at " + str(attempt["ended_at"]) if attempt.get("ending")
                      else " — no ending recorded")
            block.append(_cut("      attempt " + str(attempt["episode"]) + " " + str(attempt["attempt_id"])
                              + (" (current)" if attempt.get("live") else "") + ending, columns))
            for cause in attempt["causes"]:
                block.extend("        " + part for part in textwrap.wrap(str(cause), width=max(1, columns - 8), break_on_hyphens=False, replace_whitespace=False, drop_whitespace=False))
        if "context" in attempt:
            # Job 05K: resumed or fresh, and why, for every attempt.
            block.append(_cut("      attempt " + str(attempt["episode"]) + " " + str(attempt["context"]), columns))
        if "inbox_delivery" in attempt:
            block.append(_cut("      inbox delivery only; comprehension and action unknown — sequence " + str(attempt["inbox_delivery"]) + "; attempt " + str(attempt["attempt_id"]), columns))
        if "inbox_refused" in attempt:
            block.append(_cut("      inbox acknowledgement refused: " + str(attempt["inbox_refused"]) + " — fetch cursor unchanged; attempt " + str(attempt["attempt_id"]), columns))
    for fact in phase["facts"]:
        if job_observation.is_command_fact(fact):
            # 02Y R2: a printed command is never escaped, cut or split mid-word.
            label, command = job_observation.split_command_fact(fact)
            block.extend(command_lines(label, command, columns, indent=6))
            continue
        block.extend("      " + part for part in textwrap.wrap(str(fact), width=max(1, columns - 6), break_on_hyphens=False, replace_whitespace=False, drop_whitespace=False))
    for line in phase.get("verifier_details", []):
        block.extend("      " + part for part in textwrap.wrap(line, width=max(1, columns - 6), replace_whitespace=False, drop_whitespace=False))
    block.append(_cut("      " + str(phase["duration"]) + " · " + str(phase["timeout"])
                      + " · activity " + str(phase["activity"])
                      + " · operation " + str(phase["operation"]), columns))
    if phase["model_attribution"]:
        block.append(_cut("      " + str(phase["model_attribution"]), columns))
    if phase.get("worker_identity"):
        block.append(_cut("      " + str(phase["worker_identity"]), columns))
    return block


NO_ROUNDS_SOURCE = "this status source cannot read the recorded rounds; open the TUI with --instance"


def _story(view, held):
    """094: the selected Run's rounds (`job_observation.run_rounds`) from this reading's recorded exchange,
    or the same model saying why there is none yet."""
    seen, job = held[1], held[2]
    if isinstance(view.rounds, dict) and view.rounds.get("job_id") == job.get("job_id"):
        return job_observation.run_rounds(view.document or {}, job, view.rounds, seen=seen)
    why = (view.rounds_failure if view.rounds_failure == NO_ROUNDS_SOURCE
           else "the recorded rounds could not be read: " + str(view.rounds_failure) if view.rounds_failure
           else "reading the recorded rounds…")
    return job_observation.run_rounds(view.document or {}, job, None, seen=seen, unavailable=why)


def _details_block(state, view, held, phase, chosen, columns, *, label=None, label_width=15, story=None):
    """094: one phase of a Run's Details: every diagnostic as before (`_phase_block`) with `d`, else in plain words."""
    if state.diagnostics:
        return _phase_block(phase, chosen, columns, label=label, label_width=label_width)
    return _plain_block(phase, chosen, columns, story or _story(view, held), label=label, label_width=label_width)


def _plain_block(phase, chosen, columns, story, *, label=None, label_width=15):
    """094 (owner 2026-12-22): a phase in plain words. Its head line (state, round N, elapsed, worker
    model@level); selected, its reason and what it owes the owner (`job_observation.owner_facts`: pending
    actions and their commands) whole -- a host phase's facts are its own notes, all shown -- then every round of its exchange in
    order (`job_observation.rounds_lines`): each attempt's time, cost and outcome, then the implementer's
    report or the review's verdict and findings, wrapped by display cells and never cut."""
    mark = "> " if chosen else "  "
    head = next((one for one in story["phases"] if one["phase"] == phase["stage_id"]), None)
    line = mark + (str(phase["role"]) if label is None else label).ljust(label_width) + " " + (
        job_observation.phase_head(head) if head else str(phase["row_position"]))
    if not chosen:
        return [_cut(line, columns)] + ([_cut("      " + str(phase["reason"]), columns)] if phase["reason"] else [])
    block = [line] if cells(line) <= columns else _authored(line, columns)
    if phase["reason"]:
        block.extend(_authored(job_observation.visible_line(phase["reason"]), columns, "      "))
    host = phase.get("operation") == "host phase"
    for fact in (phase["facts"] if host else job_observation.owner_facts(phase["facts"])):
        if job_observation.is_command_fact(fact):
            words, command = job_observation.split_command_fact(fact)
            block.extend(command_lines(words, command, columns, indent=6))
        else:
            block.extend(_authored(job_observation.visible_line(fact), columns, "      "))
    if host:
        return block
    for depth, text in job_observation.rounds_lines(story, phase["stage_id"]):
        block.extend(_authored(job_observation.visible_line(text), columns, "      " + "  " * depth))
    return block


OVERFLOW_NOTE = "(ONE command: it is hard-wrapped at the screen edge; join the lines below with nothing between them)"


def cells(text):
    """Terminal display cells: wide and fullwidth characters take 2, combining
    and other zero-width characters 0, everything else 1 (02Y R4)."""
    import unicodedata
    return sum(0 if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Me", "Cf")
               else 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in text)


def command_lines(label, command, columns, *, indent):
    """02Y R2-R4: `label command` on one line when it fits. Otherwise the
    label, then the command split only BETWEEN shell words with ` \\`
    continuations, so a paste of the lines runs exactly the same words. When
    even that cannot fit (one quoted word wider than the screen, or a command
    not in canonical shell-quoted form), the command is hard-wrapped at the
    screen edge with no indent -- the pieces concatenate to it exactly --
    under a note saying it is one line. Widths are display cells."""
    pad = " " * indent
    if cells(pad + label + " " + command) <= columns:
        return [pad + label + " " + command]
    words = []
    for part in command.split(" && "):
        try:
            quoted = [shlex.quote(word) for word in shlex.split(part)]
        except ValueError:
            quoted = []
        if not quoted or " ".join(quoted) != part:
            return _hard_wrapped(pad, label, command, columns)
        words += (["&&"] if words else []) + quoted
    lines, current = [pad + label], pad + "  " + words[0]
    for word in words[1:]:
        if cells(current + " " + word + " \\") > columns:
            lines.append(current + " \\")
            current = pad + "    " + word
        else:
            current += " " + word
    lines.append(current)
    if any(cells(line) > columns for line in lines):
        return _hard_wrapped(pad, label, command, columns)
    return lines


def _hard_wrapped(pad, label, command, columns):
    """Pieces of at most `columns` cells; a zero-width mark stays with its base."""
    width = max(2, columns)
    pieces, current, used = [], "", 0
    for char in command:
        size = cells(char)
        if current and size and used + size > width:
            pieces.append(current)
            current, used = "", 0
        current += char
        used += size
    pieces.append(current)
    return [pad + label] + textwrap.wrap(OVERFLOW_NOTE, width=width, initial_indent=pad, subsequent_indent=pad) + pieces


def _status_lines(work, labels, observed_at, columns, *, phase=None, indent=""):
    """05N: Details' progress status in full (wrapped, with author and age),
    the host phase when the Run is a host Run, and the live labels -- the
    same `labels` the L filter matches. Nothing for what the Job lacks.
    Wrapped by DISPLAY CELLS (02Y's `cells`), so `paint` cuts nothing."""
    said = [job_observation.progress_line(work, observed_at), ("Phase: " + phase) if phase else None]
    return [part for line in said if line for part in _filled(line.split(" "), columns, indent)] + _labels_lines(labels, columns, indent)


def _filled(tokens, columns, indent=""):
    """Tokens joined by one space into lines of at most `columns` display
    cells (wide characters take 2, combining marks 0). A line breaks only
    BETWEEN tokens; a token wider than a whole line is hard-wrapped by
    character, a zero-width mark staying with its base. Continuation lines
    are indented two more. Every character of every token appears."""
    columns = max(2, columns)
    first = indent if cells(indent) + 2 <= columns else ""
    more = first + "  " if cells(first) + 4 <= columns else first
    lines, current, used, empty = [], first, cells(first), True
    for token in tokens:
        size = cells(token)
        if not empty and used + 1 + size <= columns:
            current, used = current + " " + token, used + 1 + size
            continue
        if not empty:
            lines.append(current)
            current, used, empty = more, cells(more), True
        for char in token:
            wide = cells(char)
            if wide and used + wide > columns:
                lines.append(current)
                current, used = more, cells(more)
            current, used = current + char, used + wide
        empty = empty and not token
    lines.append(current)
    return [one for one in lines if one.strip()]


def _labels_lines(labels, columns, indent=""):
    """05N: every label, every character, never clipped. One line when it
    fits; a narrower terminal continues it on the next lines BETWEEN labels,
    and only a single label longer than a whole line is hard-wrapped by
    character. No "…" in Details. Widths are display cells."""
    words = [one for one in labels or () if isinstance(one, str) and one]
    if not words:
        return []
    return _filled(["Labels:"] + [word + ("," if index < len(words) - 1 else "") for index, word in enumerate(words)],
                   columns, indent)


def _work_details(view, held, columns):
    """05N: a parked Job's COMPLETE Details lines -- its fields with the
    progress status and the live labels after the Job ID and name. The keys
    (`step`) and the paint (`frame`) both read this one list."""
    seen = held[1]
    status = _status_lines(held[2], _row_labels(seen, held[2]), view.observed_at, columns)
    return _detail_lines(seen['details'][:2], columns) + status + _detail_lines(seen['details'][2:], columns)


def _information(view, held, columns):
    """05N: a Run detail's COMPLETE Job information block: the Job's identity
    and full objective (04H), then its progress status, the host phase beside
    it (the row no longer says it) and the Job's live labels. The keys and
    the paint both read this one list."""
    seen, job = held[1], held[2]
    document = view.document or {}
    # 08B: wrapped by DISPLAY CELLS (`_filled`), like the status lines, so painting cuts no wide character.
    identity = [part for line in job_observation.job_identity_lines(document, job) for part in _authored(line, columns, "  ")]
    # 098: the Job's own project binding, in the body (the title no longer carries it).
    identity += _authored(job_observation.visible_line("Project: " + seen["project_name"] + " · Team: " + seen["team_name"]), columns, "  ")
    work = next((one for one in document.get("works") or ()
                 if isinstance(one, dict) and one.get("work_id") == job_observation.run_work_id(job)), {})
    phase = seen["wait_reasons"][0] if seen["headline"] == job_observation.HOST and seen["wait_reasons"] else None
    # 083: each phase's worker (provider, model@level), wrapped whole and
    # scrolled with the rest of this block, never pinned above it.
    workers = textwrap.wrap(seen["workers"], width=max(1, columns - 2), break_on_hyphens=False) if seen.get("workers") else []
    return (identity + _status_lines(work, _row_labels(seen, job), view.observed_at, columns, phase=phase, indent="  ")
            + ["  " + part for part in workers])


def _detail_lines(details, columns):
    """08B: each line of each detail (an objective has many), wrapped by DISPLAY CELLS (`_filled`), so
    painting cuts no wide character and every character of a 32 KiB objective is shown."""
    return [part for detail in details for line in detail.split("\n") for part in _authored(line, columns)]


def _authored(line, columns, indent=""):
    """08B: one authored line wrapped by DISPLAY CELLS (`_filled`), its leading spaces kept as part of its
    indent (so an indented line stays indented) and a blank line kept as one empty line."""
    body = line.lstrip(" ")
    return _filled(body.split(" "), columns, indent + " " * (len(line) - len(body))) or [""]


def _body_lines(value):
    """Readable complete structured request/reply content, including evidence."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key) + ":"
            yield from _body_lines(item)
    elif isinstance(value, list):
        for item in value:
            yield "-"
            yield from _body_lines(item)
    else:
        yield from str(value).split("\n")


def _thread_lines(view, columns):
    if view.thread_failure:
        raw = ["Main thread unavailable: " + str(view.thread_failure)]
    elif view.thread is None:
        raw = ["Loading main thread…"]
    else:
        thread = view.thread
        entries = thread["entries"]
        numbers = {entry["message_id"]: index for index, entry in enumerate(entries, 1)}
        requests = {entry["request_id"]: entry for entry in thread["requests"]}
        rulings = {entry["message_id"]: entry for entry in thread["rulings"]}
        replies = {}
        for entry in entries:
            target = entry.get("reply_to") or entry.get("request_id")
            if target:
                replies.setdefault(target, []).append(entry)
        def link(identity):
            return "#" + str(numbers[identity]) + " " + identity if identity in numbers else str(identity)
        raw = ["Thread: " + thread["thread_id"]] if entries else ["No messages in main thread."]
        for index, entry in enumerate(entries, 1):
            identity = entry["message_id"]
            kind = entry["kind"]
            raw.extend(["", "#%d %s | %s | %s" % (index, entry["author"], entry["recorded_at"], kind),
                        "Message: " + identity])
            if entry.get("phase"):
                raw.append("Phase: " + entry["phase"])
            target = entry.get("reply_to") or entry.get("request_id")
            if target:
                raw.append("Reply to " + link(target))
            linked = replies.get(identity, [])
            if kind in ("finding-request", "clarification-request"):
                question = requests.get(identity)
                if question and question["state"] != "open":
                    raw.append("ANSWERED — " + question["state"])
                elif any(reply["kind"] == "escalation" for reply in linked):
                    raw.append("OWNER DECISION REQUIRED")
                elif linked:
                    raw.append("ANSWERED")
                else:
                    raw.append("Awaiting reviewer reply")
            elif kind == "main.note":
                raw.append("Routine note — no scheduling effect")
            if linked:
                raw.append("Replies: " + "; ".join(link(reply["message_id"]) for reply in linked))
            if identity in rulings:
                ruling = rulings[identity]
                raw.append("RULING — " + ruling["status"])
                if ruling.get("supersedes"):
                    raw.append("Supersedes: " + "; ".join(link(target) for target in ruling["supersedes"]))
            raw.extend(_body_lines(entry["body"]))
    # Preserve paragraph breaks and every character; terminal control bytes are
    # visible escapes, never executable terminal controls. No body ellipsis.
    lines = []
    for line in raw:
        safe = job_observation.visible_line(line)
        lines.extend(textwrap.wrap(safe, width=max(1, columns), replace_whitespace=False,
                                   drop_whitespace=False, break_on_hyphens=False) or [""])
    return lines


# 05S round 3 (S3): the most rows the list gives the temp-space notices.
TEMP_NOTICE_ROWS = 3
TEMP_NOTICE_PAGE = ":workers"


def _temp_space_area(document, columns, room):
    """05S round 3 (S3): the Job list's temp-space notices, in AT MOST
    `TEMP_NOTICE_ROWS` lines and never more than `room` (what the terminal
    has left beside one row of the list). Answers (lines, a marker for a
    head line or None).

    A NOTICE IS NEVER CUT INTO SOMETHING ELSE. When every notice fits whole,
    each is printed whole. Otherwise the first line says so: how many there
    are, of which kind, how many of them are shown, and the page that prints
    every one whole (`:workers`); then as many briefs as fit, each leading
    with its attempt and its cause and ending in the ellipsis when cut. So
    no cut cause reads as a whole one, and no partial list as the whole
    list. With no row to spare a head line carries the marker instead.

    Round 4: NEITHER A COUNT NOR THE PAGE IS EVER CUT. The summary line is
    the longest wording that fits the terminal whole (`_temp_space_summary`),
    and the marker -- the number of notices and `:workers` -- is placed
    whole by its caller, which cuts the line it joins to make room."""
    notices = job_observation.temp_space_notices(document)
    if not notices:
        return [], None
    limit = min(TEMP_NOTICE_ROWS, room)
    if limit < 1:
        return [], " · temp space NOT settled: %d (%s)" % (len(notices), TEMP_NOTICE_PAGE)
    if len(notices) <= limit and all(len(one["whole"]) <= columns for one in notices):
        return [one["whole"] for one in notices], None
    refused = sum(one["kind"] == "unstarted" for one in notices)
    shown = notices[:limit - 1]
    return [_temp_space_summary(refused, len(notices) - refused, len(shown), len(notices), columns)] \
        + [_cut("  " + one["brief"], columns) for one in shown], None


def _temp_space_summary(refused, left, shown, total, columns):
    """The bounded area's first line: what is not settled, how much of it is
    shown, and where all of it is. THE LONGEST WORDING THAT FITS WHOLE, down
    to the total and the page alone, so the supported 60-column terminal
    reads every count it is given and never a cut one."""
    long = " · ".join(text for text in (
        "%d refused recover%s" % (refused, "y" if refused == 1 else "ies") if refused else "",
        "%d remainder%s" % (left, "" if left == 1 else "s") if left else "") if text)
    short = ", ".join(text for text in ("%d refused" % refused if refused else "",
                                        "%d remainder%s" % (left, "" if left == 1 else "s") if left else "") if text)
    forms = ("Temp space NOT settled (whole text " + TEMP_NOTICE_PAGE + "): " + long + " · %d of %d shown" % (shown, total),
             "Temp space NOT settled (" + TEMP_NOTICE_PAGE + "): " + short + "; %d of %d shown" % (shown, total),
             "Temp NOT settled (" + TEMP_NOTICE_PAGE + "): " + short + "; %d/%d" % (shown, total),
             "Temp NOT settled (" + TEMP_NOTICE_PAGE + "): %d notice%s" % (total, "" if total == 1 else "s"))
    return next((one for one in forms if len(one) <= columns), _cut(forms[-1], columns))


def _temp_space_lines(document, columns):
    """05S round 3 (S3): the workers page's temp-space section: every
    top-level notice whole, wrapped and never cut, or nothing."""
    notices = job_observation.temp_space_notices(document)
    if not notices:
        return []
    lines = ["Temp space NOT settled: %d notice%s" % (len(notices), "" if len(notices) == 1 else "s")]
    for one in notices:
        lines.extend(job_observation.wrapped("  " + job_observation.visible_line(one["whole"]), max(20, columns), indent="      "))
    return lines + [""]


def _worker_lines(document, columns):
    """The workers page body: a few lines per published worker, every word
    from `job_observation.worker_rows` over the same status snapshot."""
    held = (document or {}).get("admission_control")
    if not held:
        return ["This snapshot publishes no worker state (no admission control)."]
    if "unavailable" in held:
        return [_cut("Worker state unavailable: " + str(held["unavailable"]), columns)]
    lines = []
    for row in job_observation.worker_rows(document):
        if row["basis"] == "reservation" and row["state"] == "held" and row["seconds"] is not None:
            timing = "held · since reservation " + _age(row["seconds"])
        else:
            timing = row["state"] + " for " + _age(row["seconds"])
        lines.append(_cut(str(row["worker_id"]) + "   " + (row["role"] or "role unknown")
                          + "   " + timing + (" · draining" if row["draining"] else "")
                          + (" · LOCKED" if row["locked"] else "")
                          + (" · PAUSED" if row.get("paused") else ""), columns))
        # 02Y review R1: the reason, owner, time and the whole unlock command
        # are wrapped, never cut.
        for said, unlock in row["locked"]:
            lines.extend(textwrap.wrap(said, width=max(20, columns), initial_indent="      ",
                                       subsequent_indent="        ", break_long_words=True, break_on_hyphens=False))
            # The unlock command is never escaped, cut or split mid-word (R2).
            lines.extend(command_lines("unlock:", unlock, columns, indent=8) if unlock
                         else ["        unlock: (no command can be printed here)"])
        # 05U: the paused account, who and when, and the whole resume command.
        for said, resume in row.get("paused") or ():
            lines.extend(textwrap.wrap(said, width=max(20, columns), initial_indent="      ",
                                       subsequent_indent="        ", break_long_words=True, break_on_hyphens=False))
            lines.extend(command_lines("resume:", resume, columns, indent=8) if resume
                         else ["        resume: (no command can be printed here)"])
        profile = (("provider " + row["provider"] + " · ") if row["provider"] else "") \
            + ("profile " + row["profile"] if row["profile"] else "no pool facts in this snapshot") \
            + ((" · " + row["participant"]) if row["participant"] else "")
        lines.append(_cut("      " + profile, columns))
        if row["job_id"] or row["stage_id"]:
            job = "Job " + (row["work_display"] or "(no display id in this snapshot)") \
                + " · Run " + str(row["job_id"] or "unknown")
            if row["bound"]:
                lines.append(_cut("      bound to " + job
                                  + (" · role " + str(row["stage_kind"]) if row["stage_kind"] else ""), columns))
            else:
                lines.append(_cut("      " + job + (" · stage " + str(row["stage_kind"] or row["stage_id"])
                                                    if (row["stage_kind"] or row["stage_id"]) else ""), columns))
    return lines or ["No workers are published in this snapshot."]


def frame(state, snapshot, now, wall_now, rows, columns, *, view=None, blink=()):
    """The whole screen (`_frame`), its current view's tab marked (083)."""
    return _with_tab(_frame(state, snapshot, now, wall_now, rows, columns, view=view, blink=blink))


def _frame(state, snapshot, now, wall_now, rows, columns, *, view=None, blink=()):
    """The whole screen as text. Pure: the same inputs paint the same lines.

    `blink` holds the Jobs (`job_identity`) whose headline, labels or archive
    state changed within `BLINK_SECONDS`; whatever visible index row shows
    such a Job now lands in `Frame.blinking`.
    """
    rows, columns = max(1, rows), max(1, columns)
    # 098: the team and project in every title, from this snapshot's instance catalog.
    state = dataclasses.replace(state, site=site_forms(snapshot.document))
    said = banner(snapshot, now, wall_now)
    # 05I: a fresh snapshot paints no freshness line at all, not a blank one.
    saying = [_cut(said, columns)] if said else []
    # 08D (finding D51): a retired or awaiting instance says so on every page, under the title.
    saying = ([_cut(state.retired, columns)] if state.retired else []) + saying
    # 067: the help page, the command line and its answers are painted in EVERY
    # state -- too small a terminal, the first snapshot still loading, a
    # selected project gone -- so `:help` is never hidden.
    if state.screen == HELP_PAGE:
        return _help_frame(state, saying, rows, columns)
    if rows < MIN_ROWS or columns < MIN_COLUMNS:
        small = _cut("terminal too small: needs %dx%d" % (MIN_COLUMNS, MIN_ROWS), columns)
        if state.editing == "command" or state.message:
            return _composed([small], "", state, rows, columns)
        return Frame(tuple([small] + [""] * (rows - 1)), None, state)
    if snapshot.document is None and snapshot.failure in (None, "not read yet"):
        return _composed([_view_title(state, LIST, "", columns)] + ([_cut(state.retired, columns)] if state.retired else [])
                         + ["Loading first snapshot…"], LIST_KEYS, state, rows, columns)
    if view is None:
        view = label_view(view_of(snapshot, state.project, state.archive), state.labels)
    state = settle(state, view)
    if view.failure:
        return _composed([_view_title(state, LIST, "Project filter unavailable", columns)] + saying + [_cut(view.failure, columns)], LIST_KEYS, state, rows, columns)
    if state.screen == THREAD:
        held = view.job(state.job_id)
        head = [_titled(state, "Main inbox | " + str(state.job_id), columns)] + saying + [
                _cut("Read only; no acknowledgement. Use CLI to reply.", columns)]
        details = _thread_lines(view, columns) if held else [str(state.job_id) + ABSENT]
        height = rows - len(head) - 1
        top = max(0, min(state.thread_line, len(details) - height))
        body = details[top:top + height]
        state = dataclasses.replace(state, thread_line=top)
        at, keys = None, " ↑↓ PgUp/PgDn Home/End | Esc detail | r refresh | q quit"
    elif state.screen == WORKERS:
        # 03T: read-only, from the same published snapshot the list reads.
        worker_line = job_observation.worker_header(snapshot.document or {})
        role_line = job_observation.worker_role_line(snapshot.document or {})
        head = [_view_title(state, WORKERS, worker_line, columns)] \
            + ([_cut(role_line, columns)] if role_line else []) + saying + [""]
        # 05S round 3 (S3): every temp-space notice WHOLE, wrapped and never
        # cut, above the workers whose space it is; the page scrolls.
        details = _temp_space_lines(snapshot.document or {}, columns) + _worker_lines(snapshot.document or {}, columns)
        height = max(1, rows - len(head) - 1)
        top = max(0, min(state.workers_line, len(details) - height))
        body = details[top:top + height]
        state = dataclasses.replace(state, workers_line=top)
        at, keys = None, WORKERS_KEYS
    elif state.screen == LIST:
        waiting = sum(1 for one in view.jobs if one[1]["headline"] == DECISION_NEEDED)
        # S5: every row is one Job; backlog rows have no Run in this snapshot.
        count = len(view.jobs)
        work_count = sum(isinstance(one[0], tuple) for one in view.jobs)
        title = ("%d Job%s · %d need%s a decision"
                 % (count, "" if count == 1 else "s", waiting, "s" if waiting == 1 else ""))
        # 083: the same counts in fewer cells, for a terminal too narrow for the
        # tab bar and the whole words (the counts are never cut for the tabs).
        short = "%d Job%s · %d to decide" % (count, "" if count == 1 else "s", waiting)
        if work_count or 'work_read' in (snapshot.document or {}):
            title += ' · %d without a Run' % work_count
            short += ' · %d no Run' % work_count
        head = [_view_title(state, LIST, (title, short), columns),
                *saying, _cut(project_views.filter_label(snapshot.document or {}, state.project) + "; Jobs: " + state.archive, columns)]
        head[-1] = _cut(head[-1] + '; ' + work_views.availability(snapshot.document or {}), columns)
        from baton_v12.job_manager.admission_drain import summary
        admission = job_observation.admission_header(snapshot.document or {}, summary(snapshot.document or {}))
        head.extend(_cut(line, columns) for line in admission)
        notices_at = len(head)      # 05S: where the temp-space notices go, once the rest of the head is known
        filter_at = notices_at - 1 - len(admission)
        if state.labels:
            head.append(_cut(job_observation.visible_line(label_line(state.labels)), columns))
        if state.editing in ('search', 'labels'):
            head.append(_cut(('Search: ' if state.editing == 'search' else 'Labels (+include -exclude; regex, whole label): ') + state.draft, columns))
        elif state.query:
            head.append(_cut('Search: ' + state.query + ' — %d hits' % len(search_hits(view, state.query)), columns))
        blocks, selected, matches = _list_blocks(state, view, columns)
        if view.jobs:
            # 05D: the column titles and their rule, pinned above the rows.
            head.extend(_list_header(view, columns))
        # 05S round 3 (S3): THE NOTICES TAKE A BOUNDED AREA AND NEVER THE JOB
        # LIST'S: what is left once the rest of the head, the key line and one
        # row of the list are counted, and never more than `TEMP_NOTICE_ROWS`.
        area, folded = _temp_space_area(snapshot.document or {}, columns, rows - len(head) - 2)
        head[notices_at:notices_at] = area
        if folded:
            # Round 4: NO ROW TO SPARE, so one head line carries the marker --
            # WHOLE, its count and its page -- and that line's own text is cut
            # to make room: the operator's label filter or search text first
            # (the one not being typed, when there are two), else the project
            # filter line. Never the title: its counts are not this notice's to cut.
            typed = list(range(notices_at, notices_at + bool(state.labels) + bool(state.editing in ('search', 'labels') or state.query)))
            give = filter_at if not typed else typed[0] if state.editing and len(typed) == 2 else typed[-1]
            head[give] = _cut(head[give], max(0, columns - len(folded))) + folded
        # W00P: blocks pair 1:1 with the entries `_list_blocks` painted, so the
        # armed Jobs' line indices follow from the block lengths alone. Only a
        # row the snapshot still has can carry the cue; the ABSENT line has no
        # status to have changed.
        pulsing, line_at = [], 0
        present = {one[0] for one in view.jobs if job_identity(one) in blink}
        for index, job_id in enumerate(_entries(view.ids(), state.job_id, state.job_at)):
            if job_id in present:
                pulsing.extend(range(line_at, line_at + len(blocks[index])))
            line_at += len(blocks[index])
        if not blocks:
            blocks = [["  no Jobs in this filter" if state.project else "  no Jobs in this snapshot" if snapshot.document is not None
                       else "  no snapshot has been read"]]
        body, at, top = _window(blocks, selected, state.job_top, rows - len(head) - 1)
        state = dataclasses.replace(state, job_top=top)
        keys = " Enter commit | Esc cancel | Backspace edit" if state.editing in ('search', 'labels') else " n next | p previous | Esc clear | / edit | L labels | P project" if state.query else LIST_KEYS
    else:
        held = view.job(state.job_id)
        if held is None:
            head = [_titled(state, str(state.job_id) + ABSENT, columns)] + saying + [""]
            body, at, top, keys = [], None, 0, ABSENT_KEYS
        elif held[1].get('kind') == 'work':
            seen = held[1]
            front = (seen.get('work_display') + ' ') if seen.get('work_display') else ''
            # 098 (review r1): the page header names the team and project; the body keeps the Job's binding.
            head = [_titled(state, front + seen['job_name'] + '   ' + seen['headline'], columns)] + saying
            height = rows - len(head) - 1
            # 05N: the progress status and the live labels follow the Job ID and name.
            details = _work_details(view, held, columns)
            top = min(state.stage_line, max(0, len(details) - height))
            body = details[top:top + height]
            at, keys = None, DETAIL_KEYS
        else:
            seen, job = held[1], held[2]
            front = (seen.get("work_display") + " ") if seen.get("work_display") else ""
            head = [_titled(state, front + seen["job_name"] + "   " + job_observation.tui_job_headline(seen["labelled_headline"]), columns)] + saying
            if seen["headline_reason"]:
                head.append(_cut("  " + seen["headline_reason"], columns))
            head.append(_cut("  " + seen["summary"] + " · Run age "
                             + job_observation.job_age(job, snapshot.observed_at), columns))
            head.append("")
            phases = {phase["stage_id"]: phase for phase in seen["phases"]}
            labels, label_width = _phase_labels(phases, state.job_id)
            blocks, selected = [], None
            story = None if state.diagnostics else _story(view, held)
            entries = _entries(list(phases), state.stage_id, state.stage_at)
            for index, stage_id in enumerate(entries):
                if stage_id == state.stage_id:
                    selected = index
                if stage_id in phases:
                    blocks.append(_details_block(state, view, held, phases[stage_id], stage_id == state.stage_id, columns,
                                                 label=labels[stage_id], label_width=label_width, story=story))
                else:
                    blocks.append([_cut("> " + str(stage_id) + ABSENT, columns)])
            if not blocks:
                blocks = [["  this Run publishes no phases"]]
            # 04H/05N: the Job information block leads the Run detail.
            information = _information(view, held, columns)
            identity = information + [""]
            # 05D: the phase rows are columns too; their titles and rule head them.
            titles = [_cut("  " + _title("phase", label_width).ljust(label_width) + " " + _title("status", columns), columns),
                      RULE * columns]
            blocks = [identity, titles] + blocks
            selected = None if selected is None else selected + 2
            height = rows - len(head) - 1
            tall = selected is not None and state.stage_id in phases and len(blocks[selected]) > height
            if state.info or not entries:
                # 05N review r4: THE JOB INFORMATION BLOCK, scrolled on its own
                # line by line, the titles and phases following it as they
                # fit; every line of it is reachable at any size, however
                # tall the phases are.
                hidden = max(0, len(information) - height)
                line = max(0, min(state.info_line, hidden))
                body, at, top = [one for block in blocks for one in block][line:line + height], None, state.stage_top
                keys = SCROLL_KEYS % (line, hidden - line) if state.info or hidden else DETAIL_KEYS
                state = dataclasses.replace(state, info_line=line)
            elif tall:
                # THE SELECTED PHASE ALONE, its first line pinned so the selection
                # stays in sight, and the rest moved beneath it line by line.
                block = blocks[selected]
                line = max(0, min(state.stage_line, len(block) - height))
                body, at, top = [block[0]] + block[1 + line:line + height], 0, state.stage_top
                keys = SCROLL_KEYS % (line, len(block) - height - line)
                state = dataclasses.replace(state, stage_line=line)
            else:
                body, at, top = _window(blocks, selected, state.stage_top, height)
                keys = DETAIL_KEYS
                state = dataclasses.replace(state, stage_line=0)
        state = dataclasses.replace(state, stage_top=top)
    bottom = _bottom(state, keys, rows, columns)
    lines = (head + body)[:max(0, rows - len(bottom))]
    lines += [""] * (rows - len(bottom) - len(lines))
    lines += bottom
    highlights = tuple((len(head) + row - top, start, end) for row, start, end in matches
                       if top <= row < top + len(body)) if state.screen == LIST else ()
    blinking = tuple(len(head) + row - top for row in pulsing
                     if top <= row < top + len(body)) if state.screen == LIST else ()
    return Frame(tuple(lines[:rows]), (len(head) + at if at is not None else None), state, highlights,
                 blinking)


@dataclasses.dataclass(frozen=True)
class _Display:
    snapshot: object
    views: dict
    thread_job: object = None
    thread: object = None
    thread_failure: object = None
    objective_work: object = None   # 08B: the Job whose full objective this display's document carries
    rounds_job: object = None       # 094: the Run whose recorded exchange this display carries
    rounds: object = None
    rounds_failure: object = None

    def view(self, project, archive):
        if self.snapshot.document is None:
            return View()
        found = self.views.get((project, archive))
        if found is not None:
            return found
        # A selected project can disappear between snapshots. Preserve the
        # existing explicit filter error, without rebuilding the read model.
        try:
            project_views.select(self.snapshot.document or {}, project)
        except ValueError as exc:
            return View(failure=str(exc))
        return View()


def _full_objective(document, objective_source, work_id):
    """08B: put the selected Job's FULL objective (`read_objective`) into this reading's own copy of the
    published document, in place of its summary, so the Details render it. False when it is not read;
    the summary then keeps its note naming `job status J`."""
    try:
        found = objective_source(work_id)
        if found.get("work_id") != work_id or not isinstance(found.get("objective"), str):
            return False
    except Exception:                                        # noqa: BLE001 -- the summary and its note stay
        return False
    for work in (document or {}).get("works") or ():
        if isinstance(work, dict) and work.get("work_id") == work_id:
            work.pop("objective_length", None)
            # The title is read with it, so the Details never pair a revised objective with an older title.
            work.update(objective=found["objective"], objective_revision=found["objective_revision"],
                        **({"display_name": found["title"]} if isinstance(found.get("title"), str) else {}))
    return True


def _refresh(viewer, previous, results, thread_source=None, thread_job=None, objective_source=None, objective_work=None,
             rounds_source=None, rounds_job=None):
    """Worker-owned reading and complete display preparation; no UI state."""
    snapshot = viewer.refresh()
    full = None
    try:
        if not snapshot.connected:
            views = previous.views
        else:
            # Parsed-mapping sources may reuse their dictionaries on later reads.
            # Own the published bytes so those reads cannot mutate the UI view.
            snapshot = copy.deepcopy(snapshot)
            if objective_work is not None and objective_source is not None \
                    and _full_objective(snapshot.document, objective_source, objective_work):
                full = objective_work
            viewer.snapshot = snapshot
            projects = [None, "unassigned"] + project_views.project_ids(snapshot.document or {})
            views = {(project, archive): view_of(snapshot, project, archive)
                     for project in projects for archive in job_archive.MODES}
        display = _Display(snapshot, views, objective_work=full)
    except Exception as exc:
        # A model-building failure must not publish a partially usable reading.
        old = previous.snapshot
        snapshot = job_viewer.Snapshot(old.document, received_at=old.received_at,
                                      connected=False, failure=type(exc).__name__ + ": " + str(exc),
                                      published_at=old.published_at, origin=old.origin)
        viewer.snapshot = snapshot
        display = _Display(snapshot, previous.views)
    if thread_job is not None:
        try:
            if thread_source is None:
                raise ValueError("this status source has no thread reader; open the TUI with --instance")
            thread = copy.deepcopy(thread_source(thread_job))
            if thread["job_id"] != thread_job:
                raise ValueError("thread reader returned a different Run")
            display = dataclasses.replace(display, thread_job=thread_job, thread=thread)
        except Exception as exc:
            display = dataclasses.replace(display, thread_job=thread_job, thread_failure=type(exc).__name__ + ": " + str(exc))
    if rounds_job is not None:
        # 094: the selected Run's rounds, read beside the snapshot; a failure is said in its Details.
        try:
            if rounds_source is None:
                raise ValueError(NO_ROUNDS_SOURCE)
            rounds = copy.deepcopy(rounds_source(rounds_job))
            if rounds.get("job_id") != rounds_job:
                raise ValueError("the rounds reader returned a different Run")
            display = dataclasses.replace(display, rounds_job=rounds_job, rounds=rounds)
        except Exception as exc:
            said = str(exc) if str(exc) == NO_ROUNDS_SOURCE else type(exc).__name__ + ": " + str(exc)
            display = dataclasses.replace(display, rounds_job=rounds_job, rounds_failure=said)
    results.put(display)


class Session:
    """UI-owned navigation and completed displays, with one background read."""

    def __init__(self, source, *, clock=time.monotonic, wall=time.time, interval=INTERVAL_SECONDS, project=None, archive="visible", max_snapshot_bytes=job_viewer.MAX_SNAPSHOT_BYTES, version="", retired="", host=None):
        self.thread_source = getattr(source, "read_thread", None)
        self.objective_source = getattr(source, "read_objective", None)
        self.rounds_source = getattr(source, "read_rounds", None)
        self.interval = job_viewer.checked_interval(interval)
        self.viewer = job_viewer.JobViewer(source, clock=clock, wall=wall, interval=self.interval,
                                           sleeper=lambda seconds: None, max_snapshot_bytes=max_snapshot_bytes)
        self.clock, self.wall = clock, wall
        self.state = State(project=project, archive=archive, version=version, retired=retired or "")
        # 098: the host part's reader (`host_forms`; None: no host part), read now and on each refresh tick.
        self.host = host
        self._read_host()
        self.read_at = None
        self._display = _Display(self.viewer.snapshot, {})
        self._results = queue.SimpleQueue()
        self._reader = None
        self._closed = False
        self.rows = None            # the height last painted, so keys can move within a tall phase
        # W00P (porting v11 W33): the ephemeral headline-CHANGE attention
        # state — client-local only, never persisted. The baseline maps each
        # full Job UUID to the canonical Job headline of the last complete
        # connected snapshot; the first sighting and a reconnect are cold.
        # An armed cue is a clock deadline, so it expires on elapsed time
        # alone — no key, no repaint budget, no extra store read.
        self.blink_baseline = None
        self.blink_until = {}
        self.fading = set()         # 07I: Jobs just archived, kept on the visible list while they blink

    @property
    def snapshot(self):
        return self._display.snapshot

    @property
    def view(self):
        view = self._display.view(self.state.project, self.state.archive)
        fading = {job for job in self.fading if job in self.blink_until} - {job_identity(one) for one in view.jobs}
        if fading and self.state.archive == "visible":
            # 07I: a Job archived since the last reading keeps a row -- the one
            # the unfiltered list now shows for it, saying ARCHIVED, in that
            # list's place -- until its blink expires.
            every = self._display.view(self.state.project, "all")
            order = {one[0]: index for index, one in enumerate(every.jobs)}
            jobs = list(view.jobs) + [one for one in every.jobs if job_identity(one) in fading]
            # The unfiltered list's transitions come too (the visible list's
            # own still win), so a selection on the Job's former row follows
            # it to the retained row (review r2).
            view = dataclasses.replace(view, jobs=tuple(sorted(jobs, key=lambda one: order.get(one[0], len(order)))),
                                       transitions=every.transitions + view.transitions)
        view = label_view(view, self.state.labels)
        if self.state.screen == THREAD and self._display.thread_job == self.state.job_id:
            return dataclasses.replace(view, thread=self._display.thread, thread_failure=self._display.thread_failure)
        if self.state.screen != DETAIL:
            return view
        if self.rounds_source is None:
            return dataclasses.replace(view, rounds_failure=NO_ROUNDS_SOURCE)
        if self._display.rounds_job is not None and self._display.rounds_job == self.state.job_id:
            return dataclasses.replace(view, rounds=self._display.rounds, rounds_failure=self._display.rounds_failure)
        return view

    def _read_host(self):
        if self.host is not None:
            self.state = dataclasses.replace(self.state, host=self.host())

    def read(self):
        """Request a refresh; overlapping requests coalesce into the active read."""
        if self._closed or self.state.quit or self._reader is not None:
            return False
        self._read_host()
        # A blocked read must not keep the terminal process alive on quit.
        # The daemon owns only its reader and result queue, never curses/state.
        self._reader = threading.Thread(target=_refresh, args=(self.viewer, self._display, self._results, self.thread_source,
                                              self.state.job_id if self.state.screen == THREAD else None,
                                              self.objective_source, self._objective_wanted(),
                                              self.rounds_source, self._rounds_wanted()),
                                        name="job-tui-refresh", daemon=True)
        self._reader.start()
        return True

    def poll(self):
        """Adopt a complete result on the UI thread, preserving current identities."""
        if self._closed or self._reader is None or self._reader.is_alive():
            return False
        self._display = self._results.get_nowait()
        self._reader = None
        self.read_at = self.clock()
        self._observe_headlines()
        self.state = settle(self.state, self.view)
        if self.state.screen == THREAD and self._display.thread_job != self.state.job_id:
            self.read_at = None  # selected while the previous single-flight read was in progress
        wanted = self._objective_wanted()
        if wanted is not None and self._display.objective_work != wanted:
            self.read_at = None  # 08B: Details opened on a summarized Job; read its full objective now
        if self._rounds_wanted() is not None and self._display.rounds_job != self.state.job_id:
            self.read_at = None  # 094: Details opened on another Run while a read was in flight; read its rounds now
        return True

    def _rounds_wanted(self):
        """094: the Run whose rounds the Details need: the selected one, on DETAIL, when it is a Run and the
        source can read rounds (a status file cannot: its Details say so, and no read is made for them)."""
        if self.rounds_source is None or self.state.screen != DETAIL or self.state.job_id is None or isinstance(self.state.job_id, tuple):
            return None
        return self.state.job_id

    def _objective_wanted(self):
        """08B: the Work whose full objective the Details need: the selected Job's, when the screen is
        DETAIL, the source can read it, and the published objective is a summary. None otherwise."""
        if self.state.screen != DETAIL or self.objective_source is None:
            return None
        document, held = self.snapshot.document or {}, self.view.job(self.state.job_id)
        work_id = job_identity(held) if held is not None else None
        work = next((one for one in document.get("works") or () if isinstance(one, dict) and one.get("work_id") == work_id), None)
        # Once a reading carries the full text the marker is gone from it; every later reading reads it again.
        return work_id if work is not None and ("objective_length" in work or self._display.objective_work == work_id) else None

    def _observe_headlines(self):
        """W00P: compare the canonical Job headline across complete snapshots
        by full Job UUID, at the ONE adoption boundary. A true transition, or
        a Job first seen after the baseline (07P), arms (or re-arms) that row's
        cue for `BLINK_SECONDS`; an unchanged headline
        arms nothing, so keys, repaints and timer reads of the same facts are
        naturally inert. The whole published document is observed — the
        operator's project, archive and label filters never reach here, so
        filtering can neither trigger nor suppress an observation."""
        if not self.snapshot.connected:
            # A failed read loses continuity: the next connected snapshot
            # re-baselines cold, exactly like the first sighting, and no
            # armed cue may survive the re-baseline.
            self.blink_baseline = None
            self.blink_until = {}
            self.fading = set()
            return
        # 07I: every Job by its stable identity (never the row key, which
        # changes with its current Run): the headline, live labels (what the
        # row shows) and archive state of whatever row shows it now.
        held = {job_identity(one): (job_observation.index_status(one[2], one[1])[0], tuple(_row_labels(one[1], one[2])), bool(one[2].get("archived")))
                for one in self._display.view(None, "all").jobs}
        if self.blink_baseline is None:
            self.blink_baseline = held
            return
        now = self.clock()
        for job_id, facts in held.items():
            # 07P: a Job first seen after the baseline (absent from it) is a
            # change too and arms the same cue.
            before = self.blink_baseline.get(job_id)
            if before != facts:
                self.blink_until[job_id] = now + BLINK_SECONDS
                if facts[2] and before is not None and not before[2]:
                    self.fading.add(job_id)
        self.blink_baseline.update(held)

    def close(self):
        """Stop accepting results without waiting for a possibly blocked reader."""
        self._closed = True

    def filter(self, project):
        project_views.select(self.snapshot.document or {}, project)
        view = label_view(self._display.view(project, self.state.archive), self.state.labels)
        state = dataclasses.replace(self.state, project=project, job_top=0)
        if state.job_id not in view.ids():
            state = dataclasses.replace(state, job_id=None, job_at=0, screen=LIST, stage_id=None)
        self.state = settle(state, view)

    def due(self):
        return not self._closed and self._reader is None and (self.read_at is None or self.clock() - self.read_at >= self.interval)

    def key(self, name, *, page=10):
        previous_screen = self.state.screen
        if self.state.message and name is not None:
            # A command-line answer survives repaints and refreshes; the next
            # key returns the bottom row to the ordinary hints.
            self.state = dataclasses.replace(self.state, message='')
        if self.state.editing:
            if name == 'open':
                if self.state.editing == 'command':
                    self.state = command(dataclasses.replace(self.state, editing='', draft=''), self.state.draft)
                else:
                    field = 'query' if self.state.editing == 'search' else 'labels'
                    self.state = dataclasses.replace(self.state, **{field: self.state.draft}, editing='', draft='')
                    self.filter(self.state.project)
            elif name == 'back':
                self.state = dataclasses.replace(self.state, editing='', draft='')
            elif name == 'erase':
                self.state = dataclasses.replace(self.state, draft=self.state.draft[:-1])
            elif name == 'complete' and self.state.editing == 'command':
                draft, said = complete(self.state.draft)
                self.state = dataclasses.replace(self.state, draft=draft, message=said)
            elif name and name.startswith('text:'):
                self.state = dataclasses.replace(self.state, draft=self.state.draft + name[5:])
        elif name == 'command':
            self.state = dataclasses.replace(self.state, editing='command', draft='')
        elif name == 'filter' and self.state.query and self.state.screen == LIST:
            self.state = step(self.state, name, self.view)
        elif name == "archive-filter":
            archive = job_archive.MODES[(job_archive.MODES.index(self.state.archive) + 1) % len(job_archive.MODES)]
            self.state = dataclasses.replace(self.state, archive=archive, job_id=None, job_at=0, job_top=0, stage_id=None, screen=LIST)
            self.state = settle(self.state, self.view)
        elif name in ("filter", "project-filter"):
            doc = self.snapshot.document or {}
            choices = [None, "unassigned"] + project_views.project_ids(doc)
            current = choices.index(self.state.project) if self.state.project in choices else -1
            self.filter(choices[(current + 1) % len(choices)])
        elif name == "read":
            self.read()
        elif name == "help":
            self.state = dataclasses.replace(self.state, message=HELP)
        elif name is not None:
            self.state = step(self.state, name, self.view, page=page, rows=self.rows, columns=getattr(self, "columns", None),
                              spare=(0 if banner(self.snapshot, self.clock(), self.wall()) else 1) - (1 if self.state.retired else 0))
        if self.state.screen == THREAD and previous_screen != THREAD:
            self.read()
        elif self.state.screen == DETAIL and previous_screen != DETAIL and (
                self._objective_wanted() is not None or self._rounds_wanted() is not None):
            self.read()
        return self.state

    def frame(self, rows, columns):
        now = self.clock()
        if self.blink_until:
            # W00P: expiry is elapsed time at the paint boundary — nothing to
            # press, nothing to read again.
            self.blink_until = {key: until for key, until in self.blink_until.items() if until > now}
        self.fading &= set(self.blink_until)
        painted = frame(self.state, self.snapshot, now, self.wall(), rows, columns, view=self.view,
                        blink=self.blink_until)
        self.state, self.rows, self.columns = painted.state, rows, columns
        return painted


def source_from(place, *, max_snapshot_bytes=job_viewer.MAX_SNAPSHOT_BYTES):
    """The status file, opened read-only and read to the viewer's own bound."""
    limit = job_viewer.checked_snapshot_limit(max_snapshot_bytes)

    class PublishedBytes(bytes):
        pass

    def read():
        with open(place, "rb") as handle:
            taken = PublishedBytes(handle.read(limit + 1))
            taken.published_at = os.fstat(handle.fileno()).st_mtime
            taken.archive = lambda marker: job_archive.read_archive(place, marker)
            return taken
    return read


_NAMED = {"?": "help", "i": "inbox", "d": "diagnostics", ":": "command", "/": "search", "L": "labels", "P": "project-filter", "a": "archive-filter", "p": "filter", "k": "up", "j": "down", "g": "home", "G": "end", "n": "next", "r": "read",
          "q": "quit", "\n": "open", "\r": "open", "l": "open", "h": "back", "\t": "complete",
          "\x1b": "back", "\x7f": "back", "\x08": "back", "\x03": "quit"}


def key_name(code, curses=None):
    """A terminal key code as one of this program's key names, or None."""
    if curses is not None:
        special = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_PPAGE: "pgup",
                   curses.KEY_NPAGE: "pgdn", curses.KEY_HOME: "home", curses.KEY_END: "end",
                   curses.KEY_ENTER: "open", curses.KEY_RIGHT: "open", curses.KEY_LEFT: "back",
                   curses.KEY_BACKSPACE: "back"}
        if code in special:
            return special[code]
    if isinstance(code, int) and 0 <= code < 256:
        return _NAMED.get(chr(code))
    return None


def row_attribute(terminal, row, painted):
    """The base attribute of one painted row, from the given curses module.

    Selection stays decided by identity, and the W105-ported whole-row pulse
    is COMPOSED into the base attribute rather than overpainted — that is what
    keeps a selected changed row reverse AND blinking, keeps the status text
    itself untouched, and lets the search overpaint inherit the cue instead of
    erasing it from the very cells the eye goes to."""
    attribute = terminal.A_REVERSE if row == painted.selected else terminal.A_NORMAL
    if row in painted.blinking:
        attribute |= terminal.A_BLINK
    return attribute


def fit_cells(line, columns):
    """The longest prefix of `line` within `columns` display cells, zero-width
    marks kept with their base character (02Y R5)."""
    used = 0
    for at, char in enumerate(line):
        size = cells(char)
        if size and used + size > columns:
            return line[:at]
        used += size
    return line


def paint(screen, painted, columns, terminal):
    """Paint one frame. Each line is cut by DISPLAY CELLS, and curses gets the
    whole cut line (its own length, not `columns` code points), so a line
    with combining marks or wide characters keeps its full visible suffix."""
    screen.erase()
    for row, line in enumerate(painted.lines):
        fitted = fit_cells(line, columns)
        try:
            screen.addnstr(row, 0, fitted, len(fitted), row_attribute(terminal, row, painted))
        except terminal.error:
            # Writing the bottom-right cell cannot advance the cursor and
            # reports that; the character itself has been written.
            pass
    for row, start, end in painted.highlights:
        try:
            screen.addstr(row, start, painted.lines[row][start:end], terminal.A_BOLD | terminal.A_UNDERLINE | row_attribute(terminal, row, painted))
        except terminal.error:
            pass
    if painted.tab and painted.lines and painted.tab[1] <= cells(fit_cells(painted.lines[0], columns)):
        # 083: the current view's tab in reverse video; a terminal without
        # that attribute gets it marked plainly, in capitals, same width.
        start, end = painted.tab
        name = painted.lines[0][start:end]
        try:
            reverse = bool(terminal.termattrs() & terminal.A_REVERSE)
        except (AttributeError, terminal.error):
            reverse = True  # what the terminal supports is unknown: the ordinary reverse video
        try:
            screen.addstr(0, start, name if reverse else name.upper(), (terminal.A_REVERSE if reverse else terminal.A_NORMAL) | row_attribute(terminal, 0, painted))
        except terminal.error:
            pass
    screen.refresh()


class _Signalled(Exception):
    def __init__(self, number):
        super().__init__(number)
        self.number = number


def run(place, *, interval=INTERVAL_SECONDS, source=None, project=None, archive="visible", max_snapshot_bytes=job_viewer.MAX_SNAPSHOT_BYTES, retired=""):
    """The curses loop: read keys, call the pure parts, paint. Returns the exit code."""
    import curses

    from tools import stack_command

    # 07J: every page title ends with exactly what `--version` prints, read once here.
    session = Session(source_from(place, max_snapshot_bytes=max_snapshot_bytes) if source is None else source, interval=interval, project=project, archive=archive, max_snapshot_bytes=max_snapshot_bytes, version=stack_command.version_line(observe=False), retired=retired, host=host_forms)

    def signalled(number, _frame):
        raise _Signalled(number)

    previous = {number: signal.signal(number, signalled)
                for number in (signal.SIGTERM, signal.SIGHUP)}
    screen = None
    try:
        screen = curses.initscr()
        curses.noecho()
        curses.cbreak()
        screen.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        screen.timeout(200)
        shown = None
        while not session.state.quit:
            session.poll()
            if session.due():
                session.read()
            rows, columns = screen.getmaxyx()
            # THE REAL DIMENSIONS decide the layout; a 60-column terminal is 60 columns.
            painted = session.frame(rows, columns)
            if (painted.lines, painted.selected, painted.highlights, painted.blinking, painted.tab) != shown:
                paint(screen, painted, columns, curses)
                shown = (painted.lines, painted.selected, painted.highlights, painted.blinking, painted.tab)
            try:
                code = screen.get_wch()
            except curses.error:
                continue
            if isinstance(code, str):
                if session.state.editing and code.isprintable():
                    session.key('text:' + code)
                    continue
                code = ord(code)
            if session.state.editing and code in (8, 127, curses.KEY_BACKSPACE):
                session.key('erase')
                continue
            if code in (-1, curses.KEY_RESIZE):
                continue
            session.key(key_name(code, curses), page=max(1, rows - 6))
        return 0
    except KeyboardInterrupt:
        return 0
    except _Signalled as ended:
        return 128 + ended.number
    finally:
        session.close()
        # THE TERMINAL IS RESTORED ON EVERY WAY OUT, before anything is said.
        if screen is not None:
            try:
                screen.keypad(False)
                curses.nocbreak()
                curses.echo()
                curses.endwin()
            except curses.error:
                pass
        for number, handler in previous.items():
            signal.signal(number, handler)


def main(argv=None, *, stream=None, source=None, retired=""):
    parser = argparse.ArgumentParser(
        prog="job_tui",
        description="Read-only terminal interface over a v12 status snapshot. "
                    "It reads the published document and performs no act; "
                    "leaving it does not affect any Job or Run.", allow_abbrev=False)
    parser.add_argument("--status", required=False,
                        help="path to the published status document, as `monitor` reads it")
    parser.add_argument("--interval", type=float, default=INTERVAL_SECONDS,
                        help="seconds between reads of the snapshot")
    job_viewer.snapshot_limit_argument(parser)
    project_views.arguments(parser)
    job_archive.arguments(parser)
    taken = parser.parse_args(argv)
    if taken.status is None and source is None:
        parser.error("--status is required without an instance read source")
    stream = sys.stderr if stream is None else stream
    try:
        interval = job_viewer.checked_interval(taken.interval)
        job_viewer.checked_snapshot_limit(taken.max_snapshot_bytes)
    except job_viewer.ViewerRefusal as refusal:
        print("refused: " + str(refusal), file=stream)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("refused: the TUI needs a terminal on standard input and output; "
              "use `monitor` for a plain-text view", file=stream)
        return 2
    filters = {}
    if taken.max_snapshot_bytes != job_viewer.MAX_SNAPSHOT_BYTES:
        filters["max_snapshot_bytes"] = taken.max_snapshot_bytes
    if taken.project:
        filters["project"] = taken.project
    if taken.archive != "visible":
        filters["archive"] = taken.archive
    if retired:
        filters["retired"] = retired
    try:
        if source is None:
            return run(taken.status, interval=interval, **filters)
        return run(taken.status, interval=interval, source=source, **filters)
    except Exception as failure:                    # noqa: BLE001 -- reported after the terminal is restored
        print("error: " + type(failure).__name__ + ": " + str(failure), file=stream)
        from tools import command_errors
        command_errors.print_exits(failure, stream)
        return 1


if __name__ == "__main__":                          # pragma: no cover
    sys.exit(main())
