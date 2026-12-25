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
import json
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
# 067: the page `:help` opens. (`HELP` below is the `?` legend the help page ends with.)
HELP_PAGE = "help"
# 083 (owner 2026-12-20): THE ONE LIST OF VIEWS, (key, tab name, screen), in tab
# order. Every view's title starts with a tab per entry (`tab_bar`); a later
# view (e.g. Teams) gets its tab by being added here. 09R (owner 2026-12-23):
# each tab leads with the key that opens it from any page.
VIEWS = (("J", "Jobs", LIST), ("W", "Workers", WORKERS), ("?", "Help", HELP_PAGE))
# 09R: a Job's Details has tabs of its own, (key, tab name, tab), in order.
PHASES, MESSAGES = "phases", "messages"
DETAIL_TABS = (("1", "Phases", PHASES), ("2", "Messages", MESSAGES))

# 09R: every bottom key line leads with the tab keys its page shows (a test holds each in both places).
TAB_KEYS = " J jobs  W workers  ? help |"
DETAIL_TAB_KEYS = " 1 phases  2 messages |"
LIST_KEYS = TAB_KEYS + " : cmd  / search  L labels  f for us  ↑↓ select  Enter open  m messages  p project  a archive  r read  q quit"
WORKERS_KEYS = TAB_KEYS + " ↑↓ PgUp/PgDn Home/End | Esc back | r read | q quit"
# 09R: the Phases list has the focus; Enter gives it to the selected phase below.
DETAIL_KEYS = DETAIL_TAB_KEYS + TAB_KEYS + " ↑↓ phase  Enter read it  i inbox  d diagnostics  Esc back  r read  q quit"
# 09R: a pane has the focus (the selected phase, Messages, a Job without a Run): vim keys; ? is still Help.
PANE_KEYS = DETAIL_TAB_KEYS + TAB_KEYS + " / search  n N | j k ^d ^u ^f ^b gg G ] [ | i inbox  %sq quit"
PANE_ON_PHASES = "d diagnostics  Esc list  "      # a phase's pane: d, and Esc back to the Phases list
PANE_ELSEWHERE = "Esc back  "                     # Messages, a Job without a Run: Esc leaves the Details
THREAD_KEYS = TAB_KEYS + " ↑↓ PgUp/PgDn Home/End | Esc detail | r refresh | q quit"
ABSENT_KEYS = TAB_KEYS + " Esc back   r read now   q quit"
HELP_KEYS = " J jobs W workers ? help | ↑↓ PgUp/PgDn Home/End | Esc back"     # whole at 60 columns

# 067: the single-key bindings of each screen, as `:help` lists them for the
# screen it was opened from. The bars above stay short hints (058: keys only);
# these say every key a screen answers, alternates included, and exactly what
# it does THERE: a key whose act differs by screen is in each screen's table,
# never in `EVERYWHERE`.
EVERYWHERE = ((":", "open the command line (Tab completes, Enter runs, Esc cancels)"),
              ("J W ?", "open the Jobs, Workers or Help tab, from any page"),
              ("Tab Shift-Tab", "the next or previous tab: a Job's Details' own (Phases, Messages), else Jobs, Workers, Help"),
              ("r", "read the snapshot now (in a Job's Details and main inbox, its messages too)"),
              ("P", "show the next project; when the selected Job is not in it, the Job list opens"),
              ("a", "show the next archive filter (visible, archived, all) on the Job list, from its first Job"),
              ("q Ctrl-C", "quit; nothing in the instance is affected"))
_SCROLL = (("↑↓ k j", "scroll one line"), ("PgUp/PgDn", "scroll one page"), ("Home/End g G", "go to the first or last line"))
_BACK = "Esc h ← Backspace"
_PROJECT = ("p", "show the next project, as P does")
# 09R: the keys of a focused pane (the selected phase, Messages, a Job without a Run).
_PANE = (("j k ↑↓", "scroll one line"), ("Ctrl-d Ctrl-u", "scroll half a page"), ("Ctrl-f Ctrl-b PgDn PgUp", "scroll one page"),
         ("gg G Home End", "go to the first or last line"), ("] [", "go to the next or previous section (Asked, Result, a finding, a message)"),
         ("/", "search (Enter commits, Esc cancels); matches are highlighted"),
         ("n N", "the next match below or above the last one, wrapping round the ends with a notice"))
BINDINGS = {
    LIST: (("↑↓ k j", "select the previous or next Job"),
           ("PgUp/PgDn", "move the selection one page"),
           ("Home/End g G", "select the first or last Job"),
           ("Enter l →", "open the selected Job's Details"),
           ("m", "open the selected Job's Details on its Messages tab"),
           ("/", "search Job names and IDs (Enter commits, Esc cancels)"),
           ("n", "go to the next hit, while a search is committed"),
           ("p", "go to the previous hit while a search is committed; otherwise show the next project, as P does"),
           (_BACK, "clear the committed search"),
           ("L", "edit the label filter (+include -exclude, each a regex matched against the whole label; Enter commits, Esc cancels)"),
           ("f", "show only the Jobs with new mail for us (unanswered messages from other teams), whatever the labels; f again: the label filter")),
    DETAIL: (("1 2 m", "the Phases tab (a list of the Run's phases, the selected one in full below) or the Messages tab (the whole "
                     "conversation in time order)"),
             ("↑↓ k j", "in the Phases list: select the previous or next phase (the first row is the Job's information)"),
             ("PgUp/PgDn Home/End g G", "in the Phases list: move the selection a page, or to the first or last phase"),
             ("Enter l →", "read the selected phase: the focus goes to the pane below"),
             ("Esc", "from the phase pane, back to the Phases list; otherwise return to the Job list")) + _PANE + (
             ("i", "open the Job's main inbox (a Job with a Run)"),
             ("d", "on the Phases tab, show or hide the diagnostics: every attempt, identity, time, log path, lifecycle step and model "
                   "detail of the selected phase, exactly as before; without them the phase shows what it was asked and its result"),
             _PROJECT,
             (_BACK, "return to the Job list (from the phase pane: to the Phases list)")),
    THREAD: _SCROLL + (_PROJECT, (_BACK, "return to the Job's Details")),
    WORKERS: _SCROLL + (_PROJECT, (_BACK, "return to the Job list")),
}
NO_RUN_NOTE = "A Job without a Run has no phases: its Phases tab is one pane of its information, with the pane keys."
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
    info: bool = False          # 05N/09R: the Phases list's first row, the Job's information, is selected
    diagnostics: bool = False   # 094: `d` on a Run's Details: every diagnostic, as before; else the phase in plain words
    detail_tab: str = PHASES    # 09R: the Details tab shown (`DETAIL_TABS`)
    focus: str = "list"         # 09R: on a Run's Phases tab, "list" or "pane" (the selected phase below holds the keys)
    pane_at: tuple = (0, 0)     # 09R: the Phases pane's first shown line, (section, line in it)
    messages_at: object = None  # 09R: the Messages pane's first shown line, (message, line in it); None follows the end
    pane_query: str = ""        # 09R: the committed pane search (`/`; n down, N up)
    pane_match: object = None   # 09R: (content, (section, line)) of the last match, where n and N go on from; None: the window
    pending: str = ""           # 09R: "g" after one g in a pane, waiting for the second
    workers_line: int = 0       # lines of the workers page scrolled past
    help_topic: str = ""        # 067: the command the help page explains; "" lists every command
    help_line: int = 0          # lines of the help page scrolled past
    help_from: str = LIST       # the screen `:help` was opened from: Esc returns there, and its keys are listed
    query: str = ""
    labels: str = ""
    for_us: bool = False        # 09W: `f` on the Job list: only the Jobs with new mail for us, whatever `labels` says
    editing: str = ""
    draft: str = ""
    message: str = ""           # one command-line answer (unknown command, Tab's candidates); any key clears it
    quit: bool = False
    version: str = ""           # 07J: `stack_command.version_line()`, read once at start; it ends every page header's row 1 (09Q)
    retired: str = ""           # 08D: `instance.team_notice`, read once at start; painted under every page header (`spare` counts it)
    host: tuple = ()            # 098: `host_forms()`, the host's load and memory, longest first; read on each refresh tick
    site: tuple = ()            # 098: `site_forms()`, the instance's team and project names; from each painted snapshot
    mail: str = ""              # 09W: "N for us · N waiting intake" (`mail_words`); from each painted snapshot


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
    discussion: object = None   # 09R: the selected Job's threads and posts (`job_status.read_discussion`), read on Details
    discussion_failure: object = None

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
    tab: tuple = ()             # 083: (start, end) cells of the current view's tab in header row 1 (row 0), or ()
    keys: tuple = ()            # 09R: (row, start, end) of each tab's key, painted bold and underlined
    pulse: tuple = ()           # 09R: (row, start, end) blinking cells: the Messages tab while it has new mail
    current: tuple = ()         # 09R: (row, start, end) of the current Details tab, in reverse video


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
    works = work_views.works_by_id(document)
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
# 098 (review r1): the row legend's start, then the label filter and the page header, so 60x8 still shows the
# row marker and a 60x24 screen shows both whole.
HELP = ("d (in a Run's Details): show or hide every diagnostic of the selected phase; without it the phase shows what "
        "it was asked and its result in plain words (the implementer's report, the review's verdict and each finding, whole). "
        "Details tabs: 1 Phases (the phase list above, the selected phase below; Enter reads it, Esc returns to the list), "
        "2 Messages T/N (the Job's MAIL total/new; the label blinks while N > 0). "
        "Row: > marks the selected row; Job ID; name; labels (whole labels in stored order, +N counts the rest; "
        "Details lists all); MAIL total/new (every mail message of the Job, in and out / the new ones for us, not yet "
        "answered; blinks while new > 0; blank: no mail); progress; tier; M manual (blank: automatic, or no Run); "
        "status (its word; under the row, indented: the rest -- reason, evidence, host note). "
        "L labels: +include -exclude, each a regex matched against the whole label (regex, whole label): "
        "14\\..* every 14.x label, pc|drift either. "
        "Header: tabs, then host (load: 1, 5 and 15 minute averages; mem: in use, MemTotal - MemAvailable, of the "
        "total) | version; below, the page's words (· N for us: the new mail of every Job; · N waiting intake: mail not yet received; mail unknown: not readable) | team and project (the "
        "instance catalog), right-aligned. "
        "Narrow: the host goes, then the version shortens; the team and project go before the words shorten. "
        "An ID followed by '— not in the current snapshot' is a selected Job the latest reading no longer has. "
        + job_observation.PROGRESS_LEGEND + ". host/<phase>: a host Run and its open host phase. Blank progress: no phase started yet. "
        + job_observation.TIER_LEGEND + ". "
        "In a Run's Phases list the first row is the Job's information (objective, progress status, labels). "
        "? marks a contradiction or damaged value in a row.")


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
            + [""] + wrapped("Keys on every screen") + _table(EVERYWHERE, columns)
            + [""] + wrapped("Rows, markers and cells") + wrapped(HELP, "  "))


def _help_height(rows, spare):
    """The help page's body rows: beneath its header (`HEADER_ROWS`), the
    freshness line (when there is one: `spare` is 0) and a blank, above the
    key bar. A terminal below MIN_ROWS gives all but the bar to the body."""
    return rows - HEADER_ROWS - 3 + spare if rows >= MIN_ROWS else max(1, rows - 1)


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
    """098 (owner 2026-12-22): the host part of every page header (row 1), longest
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


def mail_words(document):
    """09W: the page header's mail words, read from the snapshot's instance `mail` member as the shared status read
    composed it (`work_views.mail_member`): "N for us" (the new mail of every Job) and "N waiting intake" (this
    mailbox's messages not yet received), each when not zero; "mail unknown" when it says `unavailable` (no count is
    shown); "" with nothing to say or no member."""
    held = document.get("mail") if isinstance(document, dict) else None
    if not isinstance(held, dict):
        return ""
    if held.get("unavailable"):
        return "mail unknown"
    return " · ".join("%d %s" % (held[key], words) for key, words in (("for_us", "for us"), ("waiting_intake", "waiting intake"))
                      if isinstance(held.get(key), int) and held[key])


def site_forms(document):
    """098 (owner 2026-12-22: one instance serves one team and one project):
    the team and project every page header names (row 2), as names alone -- "T · P"
    (owner 2026-12-23, Job 09P: no "team " / "project " words) -- from the
    snapshot's instance catalog (`project_catalog`: the authority's
    catalog_teams / catalog_projects), never a Job's binding. One form; no
    readable catalog: ()."""
    catalog = (document or {}).get("project_catalog") if isinstance(document, dict) else None
    if not isinstance(catalog, dict) or catalog.get("state") != "available":
        return ()
    def names(rows):
        # Review r1: a malformed list names nothing, and a name is one terminal-safe line.
        return ", ".join(dict.fromkeys(job_observation.visible_line(row["display_name"]) for row in (rows if isinstance(rows, list) else ())
                                       if isinstance(row, dict) and isinstance(row.get("display_name"), str) and row["display_name"].strip()))
    team, project = names(catalog.get("teams")), names(catalog.get("projects"))
    named = " · ".join(one for one in (team, project) if one)
    return (named,) if named else ()


# 09Q (owner 2026-12-23): every page's header is these two rows; a page's body,
# its page size and its scroll limits count them through this one height.
HEADER_ROWS = 2
HEADER_GAP = 2      # 09Q: the fewest blank cells between the tabs and row 1's right part


def _right_justified(left, right, columns, gap=HEADER_GAP):
    """09Q: `left` at the left edge and `right` ending at the terminal's last
    cell, at least `gap` cells apart; None when they do not fit. Measured in
    display cells (`cells`), as `paint` fits each line."""
    if not right:
        return left if cells(left) <= columns else None
    room = columns - cells(left) - cells(right)
    return left + " " * room + right if room >= (gap if left else 0) else None


def _rungs(tails):
    """09Q: each tail's present parts joined by " | ", in order, each form once
    -- the one way both header rows build their candidate forms."""
    return list(dict.fromkeys(" | ".join(one for one in tail if one) for tail in tails))


def _host_rungs(state):
    """09Q row 1's right part, in the order it is tried: the host part and
    the version, each whole -- the host shortens and goes first, then the
    version shortens (`_version_rungs`), then the version goes."""
    version = _version_rungs(state.version) if state.version else []
    first = version[0] if version else None
    tails = [(one, first) for one in list(state.host) + [None]]
    tails += [(None, one) for one in version[1:]] + [(None, None)]
    return _rungs(tails)


def _word_rungs(state, words):
    """09Q row 2, in the order it is tried: the page's own words, then the
    instance's team and project (`State.site`). The team and project shorten
    and go first; only then do the words take their shorter forms."""
    words = words if isinstance(words, tuple) else (words,)
    # 09W: "· N for us" stays with the page's words, in every form (an owner to-do is never shortened away).
    words = tuple(one + " · " + state.mail if one else state.mail for one in words) if state.mail else words
    site = list(state.site)
    return _rungs([(words[0], one) for one in site + [None]] + [(one, None) for one in words[1:]])


def _header(state, words, columns):
    """09Q (owner 2026-12-23): EVERY page's header, two rows (`HEADER_ROWS`).
    Row 1: the tab bar (083) left-aligned, then -- right-justified to the
    terminal width -- the host's load and memory (098, `State.host`) and what
    `--version` prints (07J). Row 2, right-justified: the page's own words
    (its counts, the Job's name and headline, ...) and the instance's team and
    project (098, `State.site`). `words` may be a tuple of forms, longest
    first. Each row keeps the longest whole forms that fit (`_host_rungs`,
    `_word_rungs`); the tabs never shorten while they fit, and a row whose
    shortest form is still wider than the terminal is cut with `…`. A pure
    test that read no host, version or catalog paints the tabs and words alone."""
    return [_header_row(tab_bar(None)[0], _host_rungs(state), columns), _header_row("", _word_rungs(state, words), columns)]


def _header_row(left, rungs, columns):
    """09Q: THE one layout of a header line: `left` at the left edge and the
    first of `rungs` (right parts, longest first) that fits, right-justified
    by `_right_justified`. When none fits, the left part -- or, with none,
    the shortest right part -- is cut with `…`; a cut right part still ends
    at the last cell (review r1: a wide character can leave it one short)."""
    line = next((one for one in (_right_justified(left, right, columns) for right in rungs) if one is not None), None)
    if line is not None:
        return line
    cut = fit_cells(left or rungs[-1], max(0, columns - 1)) + "…"
    return cut if left else _right_justified("", cut, columns)


def _tabs(entries, current):
    """09R: `[K Name][K Name]...` for `(key, name, id)` entries: (text, the (start, end) cells of `current`'s tab or
    (), the (start, end) cells of each tab's key). The key leads its tab (owner 2026-12-23)."""
    bar, span, keys = "", (), []
    for key, name, ident in entries:
        start = len(bar)
        bar += "[" + key + " " + name + "]"
        keys.append((start + 1, start + 1 + len(key)))
        span = (start, len(bar)) if ident == current else span
    return bar, span, tuple(keys)


def tab_bar(screen):
    """083: `[J Jobs][W Workers][? Help]` from `VIEWS`, and the (start, end) cells
    of `screen`'s tab in it (() when `screen` is not a view)."""
    bar, span, _ = _tabs(VIEWS, screen)
    return bar, span


def _with_tab(painted):
    """083: the frame, marking its current view's tab when header row 1
    starts with the whole tab bar (a detail, a thread or a too-small screen
    marks none: they are not views). 09R: and each tab's key, whenever the bar is whole."""
    bar, span, keys = _tabs(VIEWS, painted.state.screen if painted.state is not None else None)
    if painted.lines and painted.lines[0].startswith(bar):
        return dataclasses.replace(painted, tab=span, keys=tuple((0, start, end) for start, end in keys) + painted.keys)
    return painted


def _help_frame(state, saying, rows, columns):
    """067: the help page. It needs no snapshot, no Job and no usable filter,
    so it is painted in every state and at every size."""
    title = ":" + state.help_topic if state.help_topic else "commands and keys"
    head = _header(state, title, columns) + saying + [""] if rows >= MIN_ROWS else []
    details = _help_lines(state, columns)
    height = _help_height(rows, 1 - len(saying))     # 08D review r2: each notice under the title takes a row
    top = max(0, min(state.help_line, len(details) - height))
    state = dataclasses.replace(state, help_line=top)
    return _composed(head + details[top:top + height], HELP_KEYS, state, rows, columns)


def _bottom(state, keys, rows, columns):
    """The bottom row(s). 03T: the vi-style command line and its answers own
    them while they are in play. A long answer wraps upward over the body
    rather than cut; 09R: any notice or answer sits above the key line."""
    def said(limit):
        if isinstance(state.message, Answer):
            return state.message.lines(limit, columns)
        return textwrap.wrap(state.message, max(1, columns))[:limit]
    if state.editing in ("command", "find"):
        # 067: Tab's answer (the candidates, or the completed command's purpose) sits above the line being typed.
        # 09R: a pane search is typed on the same line, after / (down) or ? (up).
        line = {"command": ":", "find": "/"}[state.editing] + state.draft
        line = line if cells(line) <= columns else fit_cells(line, columns - 1) + "…"
        return (said(rows - 1) if state.message and rows > 1 else []) + [line]
    if state.message and not isinstance(state.message, Answer) and rows > 1:
        # 09R: a notice or an answer sits ABOVE the key line and never replaces it, so J, W and ? always show.
        return (said(max(1, rows - 2)) or [""]) + [_cut(keys, columns)]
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
            state = dataclasses.replace(state, stage_id=None, stage_top=0, info=False, pane_at=(0, 0))
    if state.for_us and state.screen == LIST and job_id not in ids:
        job_id = None   # 09W: a Job answered leaves the `f` list; the selection moves to its first Job
    if job_id is None and ids:
        job_id = ids[0]
    if job_id in ids:
        job_at = ids.index(job_id)
    stage_id, stage_at = state.stage_id, state.stage_at
    if state.screen == DETAIL:
        held = view.job(job_id)
        steps = _steps(view, held)[0] if held is not None and held[1].get("kind") != "work" else []
        keys = [one["key"] for one in steps]
        if stage_id is None and keys:
            # 09R: Details open on the phase that ran last (the one now in hand), else the first.
            stage_id = next((one["key"] for one in reversed(steps) if one["attempt"]), keys[0])
        if stage_id in keys:
            stage_at = keys.index(stage_id)
    return dataclasses.replace(state, job_id=job_id, job_at=job_at, stage_id=stage_id, stage_at=stage_at)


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


def _closed(state, screen):
    """09R: `screen`, leaving a Job's Details: its tab, focus, selection, pane places and search are forgotten."""
    return dataclasses.replace(state, screen=screen, stage_id=None, stage_at=0, stage_top=0, info=False, detail_tab=PHASES,
                               focus="list", pane_at=(0, 0), messages_at=None, pane_query="", pane_match=None, pending="")


def _opened(state, view, tab):
    """09R: the selected Job's Details on `tab`, the focus on its Phases list."""
    return settle(dataclasses.replace(_closed(state, DETAIL), detail_tab=tab), view)


_MOVES = ("up", "down", "pgup", "pgdn", "home", "end")


def step(state, key, view, *, page=10, rows=None, columns=None, spare=0):
    """One key. Unknown keys, and keys with nowhere to go, change nothing.

    `read` is not handled here: a read is the session's act, not a movement.
    `rows` and `columns` are the screen's size, so a pane's keys move through
    the lines the paint lays out (`_detail_page`). `spare` is 1 while the
    snapshot is fresh (05I): no freshness line is painted, so every body has
    one more row. 08D: one less while the instance's team notice
    (`State.retired`) takes a row under the title.
    """
    state = settle(state, view)
    if state.screen == LIST and key == "search":
        return dataclasses.replace(state, editing="search", draft=state.query)
    if state.screen == LIST and key == "labels":
        return dataclasses.replace(state, editing="labels", draft=state.labels)
    if state.screen == LIST and key == "for-us":
        # The other list: its first Job is selected (the one selected may not be in it).
        return dataclasses.replace(state, for_us=not state.for_us, job_id=None, job_at=0, job_top=0)
    if state.screen == LIST and key == "back" and state.query:
        return dataclasses.replace(state, query="")
    if key == "quit":
        return dataclasses.replace(state, quit=True)
    held = view.job(state.job_id) if state.screen == DETAIL else None
    pane = held is not None and _pane_focus(state, held)
    # 09R: the vim meanings belong to a focused pane; everywhere else g is Home and Ctrl-d/Ctrl-u a page.
    if key == "g" and not pane:
        key = "home"
    if key in ("half-up", "half-down") and not pane:
        key = "pgup" if key == "half-up" else "pgdn"
    # 09R (owner 2026-12-23): the top tabs' keys, from any page.
    if key == "jobs":
        return state if state.screen == LIST else _closed(state, LIST)
    if key == "workers":
        return state if state.screen == WORKERS else dataclasses.replace(_closed(state, WORKERS), workers_line=0)
    if key == "help":
        # Copilot 2026-12-23 (09R round 2): ? is Help on every page, a focused pane's too; it is `:help`.
        return _help(state, [], known=COMMANDS["help"])
    if key in ("complete", "back-tab") and state.screen != DETAIL:
        order = [one[2] for one in VIEWS]
        at = order.index(state.screen) if state.screen in order else (-1 if key == "complete" else 0)
        there = order[(at + (1 if key == "complete" else -1)) % len(order)]
        return dataclasses.replace(_closed(state, there), workers_line=0, help_topic="", help_line=0, help_from=LIST)
    ids = view.ids()
    if state.screen == LIST:
        if key in _MOVES:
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
        if key in ("open", "messages") and state.job_id is not None:
            return _opened(state, view, MESSAGES if key == "messages" else PHASES)
        return state
    if state.screen == THREAD:
        if key == "back":
            return dataclasses.replace(state, screen=DETAIL)
        if key in _MOVES:
            limit = max(0, len(_thread_lines(view, columns or 80)) - max(1, (rows or 8) - HEADER_ROWS - 3 + spare))
            line = {"up": state.thread_line - 1, "down": state.thread_line + 1,
                    "pgup": state.thread_line - page, "pgdn": state.thread_line + page,
                    "home": 0, "end": limit}[key]
            return dataclasses.replace(state, thread_line=max(0, min(limit, line)))
        return state
    if state.screen == HELP_PAGE:
        if key == "back":
            # 067: Esc returns to the screen `:help` was opened from.
            return dataclasses.replace(state, screen=state.help_from if state.help_from in BINDINGS else LIST, help_line=0)
        if key in _MOVES:
            limit = max(0, len(_help_lines(state, columns or 80)) - _help_height(rows or MIN_ROWS, spare))
            line = {"up": state.help_line - 1, "down": state.help_line + 1,
                    "pgup": state.help_line - page, "pgdn": state.help_line + page,
                    "home": 0, "end": limit}[key]
            return dataclasses.replace(state, help_line=max(0, min(limit, line)))
        return state
    if state.screen == WORKERS:
        if key == "back":
            return dataclasses.replace(state, screen=LIST)
        if key in _MOVES:
            # The paint clamps to the page's own content, exactly as THREAD
            # does; `end` asks for the last window and lets the clamp decide.
            line = {"up": state.workers_line - 1, "down": state.workers_line + 1,
                    "pgup": state.workers_line - page, "pgdn": state.workers_line + page,
                    "home": 0, "end": 1 << 20}[key]
            return dataclasses.replace(state, workers_line=max(0, line))
        return state
    return _detail_step(state, key, view, held, page=page, rows=rows, columns=columns, spare=spare)


def _detail_step(state, key, view, held, *, page, rows, columns, spare):
    """09R: one key on a Job's Details: its tabs, its Phases list, and the focused pane's vim keys."""
    after = _detail_key(state, key, view, held, page=page, rows=rows, columns=columns, spare=spare)
    if key not in ("next", "previous") and after != state:
        # The last match is where n and N go on from only until anything else happens: any other key that does
        # something (a phase, a tab, Esc, Enter, d, a move) starts the next search from the view.
        after = dataclasses.replace(after, pane_match=None)
    return after


def _pane_identity(state, detail):
    """09U (copilot 2026-12-24): THE identity of what a Details pane displays, which a saved search match belongs to:
    this tab, phase and `d`, the pane's display key (`pane content`: built from the displayed inputs only, so a
    change nothing shows keeps the match and any shown change drops it) and its section count. A pane without a
    display key (a Job's or a Run's information, a placeholder) is laid out whole for every frame anyway, so its
    own lines are its identity."""
    shown = detail["pane"]
    content = detail.get("pane content")
    if content is None:
        content = _content([shown.block(index) for index in range(shown.count)])
    return (state.detail_tab, _chosen(state, detail["keys"]) if state.detail_tab == PHASES else None, state.diagnostics, content, shown.count)


def _detail_key(state, key, view, held, *, page, rows, columns, spare):
    pending, state = state.pending, dataclasses.replace(state, pending="")
    run = held is not None and held[1].get("kind") != "work"
    if key == "inbox" and run and not isinstance(state.job_id, tuple):
        return dataclasses.replace(state, screen=THREAD, thread_line=0)
    if key == "diagnostics" and state.detail_tab == MESSAGES:
        return dataclasses.replace(state, message="d shows a phase's diagnostics on the Phases tab: press 1")
    if key == "diagnostics":
        # 094: the same phase stays selected; its lines start again from the top.
        return dataclasses.replace(state, diagnostics=not state.diagnostics, pane_at=(0, 0))
    tabs = [one[2] for one in DETAIL_TABS]
    if key in ("tab-1", "tab-2", "messages", "complete", "back-tab"):
        at = tabs.index(state.detail_tab) if state.detail_tab in tabs else 0
        there = {"tab-1": PHASES, "tab-2": MESSAGES, "messages": MESSAGES,
                 "complete": tabs[(at + 1) % len(tabs)], "back-tab": tabs[(at - 1) % len(tabs)]}[key]
        return dataclasses.replace(state, detail_tab=there, pane_match=None)
    if key == "back":
        if run and state.detail_tab == PHASES and state.focus == "pane":
            return dataclasses.replace(state, focus="list")
        return _closed(state, LIST)
    if held is None:
        return state
    detail = _detail_page(state, view, held, rows or 24, columns or 80, [""] * max(0, 1 - spare))
    if not detail["pane focus"]:
        # THE PHASES LIST: the Job's information row, then one row per phase.
        if key == "open":
            return dataclasses.replace(state, focus="pane")
        if key == "search":
            return dataclasses.replace(state, focus="pane", editing="find", draft="")
        if key in _MOVES:
            keys = detail["keys"]
            # The rows the list paints: a selected phase a refresh removed stays one until left.
            chosen, at = _moved([_INFO] + _entries(keys, state.stage_id, state.stage_at), _chosen(state, keys), state.stage_at + 1, key, max(1, page))
            if chosen == _INFO:
                return dataclasses.replace(state, info=True, pane_at=(0, 0))
            moved = dataclasses.replace(state, info=False, stage_id=chosen, stage_at=keys.index(chosen) if chosen in keys else state.stage_at)
            return moved if chosen == _chosen(state, keys) else dataclasses.replace(moved, pane_at=(0, 0))
        return state
    # A FOCUSED PANE: vim's keys over the lines the paint lays out.
    field, shown = detail["field"], detail["pane"]
    height = max(1, detail["pane height"])
    at = getattr(state, field)
    at = _pane_end(shown, height) if at is None else _pane_clamp(shown, at, height)
    if key == "g":
        if pending != "g":
            return dataclasses.replace(state, pending="g")
        key = "home"
    if key == "search":
        return dataclasses.replace(state, editing="find", draft="")
    if key in ("next", "previous"):
        if not state.pane_query:
            return state
        # From the last match, not the window: a match the window cannot scroll to the top of is passed, not repeated.
        back = key == "previous"
        content = _pane_identity(state, detail)
        saved = state.pane_match
        found = _pane_find(shown, saved[1] if saved and saved[0] == content and saved[1][0] < shown.count else at, state.pane_query, back)
        if found is None:
            return dataclasses.replace(state, message="Pattern not found: " + state.pane_query)
        there, wrapped = found
        notice = ("search hit TOP, continuing at BOTTOM" if back else "search hit BOTTOM, continuing at TOP") if wrapped else ""
        # The notice takes its rows above the key line first, so the match is placed in the rows still shown.
        taken = len(_bottom(dataclasses.replace(state, message=notice), "", rows or 24, columns or 80)) - 1
        return dataclasses.replace(state, message=notice, pane_match=(content, there), **{field: _pane_clamp(shown, there, max(1, height - taken))})
    half = max(1, height // 2)
    steps = {"up": -1, "down": 1, "pgup": -height, "pgdn": height, "half-up": -half, "half-down": half}
    if key in steps:
        there = _pane_clamp(shown, _pane_moved(shown, at, steps[key]), height)
    elif key == "home":
        there = (0, 0)
    elif key == "end":
        there = None if field == "messages_at" else _pane_end(shown, height)
    elif key == "next-section":
        there = _pane_clamp(shown, (at[0] + 1, 0), height) if at[0] + 1 < shown.count else _pane_end(shown, height)
    elif key == "previous-section":
        there = (at[0], 0) if at[1] > 0 else (max(0, at[0] - 1), 0)
    else:
        return state
    return dataclasses.replace(state, pane_match=None, **{field: there})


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
    while 0 < top < len(lines) and owner[top] == owner[top - 1] and (first is None or top < first):
        # 0AF: the window starts at a block's first line, never with a row's sub-row orphaned above the next row;
        # moving down toward the selected block keeps it whole on screen.
        top += 1
    shown = lines[top:top + height]
    return shown, (first - top if first is not None and top <= first < top + height else None), top


def _row_prefix(job_id, display):
    return display or ("" if isinstance(job_id, tuple) else str(job_id)[:3])


def _row_name(seen, record):
    """The name a list row shows: the Work's, the Job's display name, else its derived name."""
    name = seen.get("work_name") or record.get("display_name")
    return name if isinstance(name, str) and name.strip() else seen["job_name"]


def _row_status(record, seen):
    """0AF (owner 2026-12-24, a view change only): `(status, detail)` of a Jobs-list row, from the model's separate
    fields, never re-split: the status is the model's index headline (`job_observation.index_status`, whole --
    compound statuses as the model composes them -- in `tui_job_headline`'s spelling on a Run's row) asked without
    the closed Job's evidence; the detail, its own sub-row, is that evidence (`closed_evidence`) and the Run's short
    reason (`index_reason`, the host note among them), "" when the model gives neither."""
    run = seen.get("kind") != "work"
    closed = (seen if seen.get("closed_settled") else {}) if run else job_observation.closed_row(record, {})
    headline = job_observation.index_status(record if run else dict(record, delivery_evidence=None), dict(seen, closed_evidence=None))[0]
    said = [closed.get("closed_evidence"), job_observation.index_reason(seen) if run else ""]
    return (job_observation.tui_job_headline(headline) if run else headline), " · ".join(one for one in said if one)


def _list_columns(view, columns, prefix_width):
    """Size the name column around the displayed IDs and statuses.

    04N: the Run's counts are a column of their own just before the status,
    which stays the row's last field; they are paid for by cutting the name.
    098 (owner 2026-12-22, one instance serves one team): no project | team
    cell; the page title names them once. 0AF (owner 2026-12-24): the status
    is its word alone (`_row_status`), so the name gets the width the rest
    took; the rest is the row's sub-row (`_list_rows`). Only a row that still does not
    fit wraps, keeping its state words whole. Returns (name, counts).
    """
    rows = [one[1] for one in view.jobs]
    status = max((len(_row_status(record, seen)[0]) for _, seen, record in view.jobs), default=0)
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
    # 09W: the MAIL column, in the cells the team and project gave back (098), paid for from the name as well.
    mail = _mail_width(view)
    # THE TITLE KEEPS NAME_KEPT COLUMNS, UNCONDITIONALLY (review r3): its first
    # character and its "…" stay whatever the labels, a long status or the
    # terminal take, so every row still names its Job; a row
    # that then does not fit wraps, exactly as a long status always has.
    name = max(NAME_KEPT, (name - labels - 2 if labels else name) - (mail + 2 if mail else 0))
    return (prefixes, prefix_width, name, progress, tier, labels)


def _works_of(document):
    """09W: {work id: Job} of a snapshot's Jobs, made once per snapshot (`_kept`)."""
    return _kept("works", (document,), lambda: work_views.works_by_id(document))


def _row_mail(view, one):
    """09W: the mail `{total, new, waiting}` of the Job a row shows (`job_identity`, `work_views.mail_of`): the same
    Job on its own row or on its Run's; None without mail."""
    return work_views.mail_of(_works_of(view.document).get(job_identity(one)))


def _mail_width(view):
    """09W: the MAIL column's width: its widest `total/new` cell and at least its title; 0 when no row has mail."""
    wanted = max((len(work_views.mail_cell(_row_mail(view, one))) for one in view.jobs), default=0)
    return max(wanted, len(COLUMN_TITLES["mail"][0])) if wanted else 0


def _mail_state_unknown(snapshot):
    """09W: why the `f` list cannot say which Jobs have new mail for us -- no snapshot read yet, the last read failed,
    or the snapshot's mail unknown (`work_views.mail_unknown`) -- or None; then it says this, never "no new mail"."""
    if snapshot.document is None:
        return "no snapshot has been read" + ("" if snapshot.failure in (None, "not read yet") else ": " + str(snapshot.failure))
    if snapshot.failure is not None:
        return "the last read failed: " + str(snapshot.failure)
    return work_views.mail_unknown(snapshot.document)


def for_us_view(view, kept=None):
    """09W (owner 2026-12-23): the `f` filter: only the Jobs with new mail for us (`work_views.for_us`, the Jobs
    `status --for-us` lists), whatever the label filter; and `kept`, the Job whose Details are open, so answering its
    mail there does not close them."""
    wanted = work_views.for_us(view.document or {})
    return dataclasses.replace(view, jobs=tuple(one for one in view.jobs if one[0] == kept or job_identity(one) in wanted))


def listed(view, state):
    """09W: the Job list a state shows: the `f` filter's (`for_us_view`) while it is on, else the label filter's."""
    if state.for_us:
        return for_us_view(view, state.job_id if state.screen in (DETAIL, THREAD) else None)
    return label_view(view, state.labels)


# 05D (owner, 2026-12-16): the index's column titles, each a short idea of
# the column and never its explanation (meanings stay in `?` help). Every
# column lists its titles longest first; the header shows the first that fits
# the column's width this frame, else the first letters of the shortest. A
# column the layout drops (no progress cell on any row) drops its title too.
# 05C: the TIER column. 098: no PROJECT or TEAM column (the page title names them).
COLUMN_TITLES = {"id": ("ID",), "name": ("JOB",), "labels": ("LABELS", "LBL", "L"), "mail": ("MAIL",),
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
    mail_width = _mail_width(view)
    line = ("  " + _title("id", prefix_width).ljust(prefix_width) + " "
            + _title("name", name_width).ljust(name_width) + "  "
            + (_title("labels", labels_width).ljust(labels_width) + "  " if labels_width else "")
            + (_title("mail", mail_width).ljust(mail_width) + "  " if mail_width else "")
            + (_title("progress", progress_width).ljust(progress_width) + "  " if progress_width else "")
            + (_title("tier", tier_width).ljust(tier_width) + "  " if tier_width else "")
            + _title("control", 1) + " " + _title("status", columns))
    return [_cut(line, columns), RULE * columns]


def _list_blocks(state, view, columns):
    """The index rows: (blocks, selected, highlights) (`_list_rows`)."""
    return _list_rows(state, view, columns)[:3]


def _list_rows(state, view, columns):
    """The index rows: (blocks, selected, highlights, pulse, own) -- `pulse` the (line, start, end) MAIL cells that
    blink while their Job has new mail (09W); a row that wraps keeps only a cell its first line still holds; `own`
    each block's count of its row's own lines (without its sub-row), the lines a changed row's cue blinks.

    0AF (owner 2026-12-24): a row shows only its status words, never free text, at any width; the text after them
    (`_row_status`) is ONE indented sub-row under it, cut to the width (`fit_cells`).
    A Job's row and its sub-row are one block: the cursor, the window and the search move by Job."""
    blocks, selected, highlights, pulse, own = [], None, [], [], []
    line_at = 0
    present = {one[0]: one for one in view.jobs}
    prefixes, prefix_width, name_width, progress_width, tier_width, labels_width = _list_layout(view, columns)
    mail_width = _mail_width(view)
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
            own.append(1)
            line_at += 1
            continue
        seen = held[1]
        headline, detail = _row_status(held[2], seen)
        name = _row_name(seen, held[2])
        shown_name = _cut(name, name_width)
        progress = seen.get("progress", "")
        labelled = (_labels_cell(_row_labels(seen, held[2]), labels_width).ljust(labels_width) + "  ") if labels_width else ""
        mail = _row_mail(view, held)
        cell = work_views.mail_cell(mail)
        if cell and mail.get("new"):
            start = len(mark) + name_width + 2 + len(labelled)
            pulse.append((line_at, start, start + len(cell)))
        labelled += (cell.ljust(mail_width) + "  ") if mail_width else ""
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
        if block[0] != line:
            pulse = [one for one in pulse if one[0] != line_at or one[2] <= len(block[0])]
        own.append(len(block))
        if detail:
            block.append(fit_cells(" " * len(mark) + detail, columns))
        blocks.append(block)
        line_at += len(block)
    return blocks, selected, highlights, pulse, own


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


def _phase_notes(phase, columns, indent="      "):
    """094: a phase's reason and what it owes the owner (`job_observation.owner_facts`: pending actions and their
    commands), whole; a host phase's facts are its own notes, all shown."""
    lines = _authored(job_observation.visible_line(phase["reason"]), columns, indent) if phase["reason"] else []
    host = phase.get("operation") == "host phase"
    for fact in (phase["facts"] if host else job_observation.owner_facts(phase["facts"])):
        if job_observation.is_command_fact(fact):
            words, command = job_observation.split_command_fact(fact)
            lines.extend(command_lines(words, command, columns, indent=len(indent)))
        else:
            lines.extend(_authored(job_observation.visible_line(fact), columns, indent))
    return lines


# 09R (owner 2026-12-23): THE DETAILS TABS. A Run's Phases tab is a compact list (`_steps`, one row per attempt of
# each phase) above the selected one in full (`_step_blocks`: Asked, then Result); its Messages tab is the Job's
# whole conversation (`_message_items`). Only what is shown is laid out: the selected phase's sections, and the
# messages the Messages window reaches (`_Pane`).
_INFO = ("information",)
STEP_TITLES = ("#", "PHASE", "WORKER", "STARTED", "TOOK", "STATUS", "OUTCOME")
STEP_WIDTHS = (3, 28, 22, 11, 10, 32)     # each column's most cells; OUTCOME takes the rest of the row


_MADE = {}       # 09R: `_kept`'s answers, by what they were made from


def _kept(name, reading, make, *also):
    """09R: THE one cache of the Details: `make()` made once per READING (the objects a refresh replaces, compared
    by identity; `()` for none) and `also` (hashable values: a width, an id, a content digest, `_content`), then
    kept. What is formatted (a phase's summary and pane, a list row, a message) is keyed by its CONTENT, so an
    unchanged refresh formats nothing again; only cheap composition is keyed by the reading."""
    key = (name, tuple(map(id, reading))) + also
    made = _MADE.get(key)
    if made is not None and all(one is other for one, other in zip(made[0], reading)):
        return made[1]
    if len(_MADE) >= 8192:
        _MADE.clear()
    answer = make()
    _MADE[key] = (reading, answer)
    return answer


def _content(*values):
    """09R: a content digest of plain values (the read model's dicts, lists and texts), for `_kept`."""
    return hash(json.dumps(values, sort_keys=True, default=str))


def _steps(view, held):
    """09R: a Run's Phases list, `(steps, story)`, made ONCE per reading (a refresh brings new objects) and kept for
    its frames: one step per attempt of each phase in the order they opened (`_story`'s exchanges), then each phase
    with no attempt yet, in its own order, numbered from 1; each with its `label`, its list row `cells` and its
    `outcome`. A step's key is its phase's id while it is that phase's latest attempt (so a selection follows the
    phase's current attempt), `<phase>#<attempt>` for an earlier one; without a recorded exchange every phase is one
    step."""
    return _kept("steps", (view.rounds, view.document, held[1], held[2], view.rounds_failure), lambda: _steps_of(view, held))


def _steps_of(view, held):
    phases = {phase["stage_id"]: phase for phase in held[1]["phases"]}
    try:
        story = _story(view, held)
    except (TypeError, ValueError, KeyError, AttributeError) as exc:
        # A damaged published Run (e.g. a list where an id belongs) keeps its phases; its rounds are said unreadable.
        story = {"phases": [], "exchanges": [], "unavailable": "the recorded rounds could not be composed: " + type(exc).__name__}
    made = sorted(((str(attempt.get("opened_at") or ""), place, one["round"], attempt["phase"] != exchange["phases"][0]), attempt)
                  for place, exchange in enumerate(story["exchanges"]) for one in exchange["rounds"]
                  for attempt in one["attempts"] if attempt["phase"] in phases)
    latest = {attempt["phase"]: attempt["attempt"] for _, attempt in made}
    heads = {one["phase"]: one for one in story["phases"]}
    steps = [dict(key=attempt["phase"] if latest[attempt["phase"]] == attempt["attempt"] else attempt["phase"] + "#" + str(attempt["attempt"]),
                  phase=phases[attempt["phase"]], head=heads.get(attempt["phase"]), attempt=attempt, exchange=order[1], round=order[2])
             for order, attempt in made]
    steps += [dict(key=stage_id, phase=phase, head=heads.get(stage_id), attempt=None, exchange=None, round=None)
              for stage_id, phase in phases.items() if stage_id not in latest]
    labels = _phase_labels(phases, held[0])[0]
    for number, one in enumerate(steps, 1):
        one.update(number=number, label=labels[one["phase"]["stage_id"]])
        # 09U: its summary is made once per display key (`display_key`): an input the row does not show (an
        # observation clock, a verdict's time, a second inside the minute shown) makes nothing again.
        one["outcome"], one["cells"] = _kept("summary", (), lambda: _summary(one), display_key(one))
    return steps, story


def _summary(step):
    outcome = _step_outcome(step)
    return outcome, _step_cells(dict(step, outcome=outcome))


def display_key(step):
    """09U (copilot 2026-12-24): the key of a step's list row (`_summary`): the exact strings its cheap cells show
    (`_shown_cells`: number, label, worker, STARTED and TOOK at their displayed resolution, status) and a digest of
    what its outcome is worded from (`_outcome_digest`); finding text is parsed only when that key changes."""
    return (tuple(_shown_cells(step)), _outcome_digest(step["attempt"]))


def _outcome_digest(attempt):
    """09U: a digest of what `_step_outcome` words an attempt's outcome from: its outcome, handoff, recap and the
    text of each verdict's findings (whose marked findings it counts)."""
    if attempt is None:
        return None
    return _content(attempt.get("outcome"), bool(attempt.get("verdicts")), attempt.get("yielded"), (attempt.get("report") or {}).get("recap"),
                    [(one.get("findings") or {}).get("text") for one in attempt.get("verdicts") or ()])


# 09U: an attempt's members its Result and its Asked lines show (`job_observation.attempt_sections`).
_SHOWN_ATTEMPT = ("role", "duration", "cost", "outcome", "problem", "report", "verdicts")


def _attempt_digest(attempt):
    """09U: a digest of what an attempt's Result sections show (the expensive texts included), or None."""
    return None if attempt is None else _content([attempt.get(name) for name in _SHOWN_ATTEMPT])


def _phase_key(state, view, held, step, steps, story, columns):
    """09U: THE display key of a phase's pane (`_step_blocks`), shared by its cache and its saved search match: with
    `d`, what its diagnostic block shows (`_diagnostic_key`); otherwise its title line (`_step_title`), its notes
    while it is the latest attempt, what its Asked reads (`_asked_from`: the judged result, the requested corrections
    or the Job's brief), its Result (`_attempt_digest`), the rounds' availability -- and the width. An input none of
    these shows (another attempt's invocation ending, an observation clock) keeps the key."""
    phase = step["phase"]
    if state.diagnostics:
        return ("d", step["label"], _diagnostic_key(phase), columns)
    how, source = _asked_from(step, steps)
    asked = ((source["number"], source["label"], source["outcome"], _attempt_digest(source["attempt"])) if source is not None
             else tuple(job_observation.job_identity_lines(view.document or {}, held[2])))
    notes = _content(phase["reason"], phase["facts"], phase.get("operation")) if step["key"] == phase["stage_id"] else phase.get("operation")
    return (_step_title(step), notes, how, step["round"], asked, _attempt_digest(step["attempt"]), (story or {}).get("unavailable"), columns)


# 09U: the members of a phase, and of each of its attempts, its diagnostic block (`_phase_block`) shows.
_DIAGNOSTIC_PHASE = ("role", "row_position", "reason", "attempt_count", "episode", "attempt_id", "admission", "facts", "verifier_details",
                     "duration", "timeout", "activity", "operation", "model_attribution", "worker_identity")
_DIAGNOSTIC_ATTEMPT = ("causes", "live", "ending", "ended_at", "episode", "attempt_id", "context", "inbox_delivery", "inbox_refused")


def _diagnostic_key(phase):
    """09U: a digest of exactly what a phase's diagnostic block shows, once per reading of the phase; a member it
    does not show (an observation clock, the Run's age) keeps it."""
    return _kept("diagnostic", (phase,), lambda: _content([phase.get(name) for name in _DIAGNOSTIC_PHASE],
                                                           [[one.get(name) for name in _DIAGNOSTIC_ATTEMPT] for one in phase.get("attempts", [])]))


def _when(instant):
    """09R: a recorded instant as `MM-DD HH:MM`, or "" when there is none."""
    text = str(instant or "")
    return text[5:10] + " " + text[11:16] if len(text) >= 16 and text[10:11] == "T" else text


def _step_outcome(step):
    """09R: what the step came to, in a few words: a review's verdict and its marked findings ("CHANGES REQUESTED ·
    5 findings"), a producer's proposal and its changed files ("proposal · 14 files"), or its handoff when it yielded
    the phase, else its attempt's outcome."""
    attempt = step["attempt"]
    if attempt is None:
        return ""
    if attempt.get("verdicts"):
        count = job_observation.finding_count(attempt)
        return str(attempt.get("outcome") or "").upper() + ("" if count is None else " · %d finding%s" % (count, "" if count == 1 else "s"))
    if attempt.get("yielded"):
        return "handoff"
    recap = (attempt.get("report") or {}).get("recap")
    if isinstance(recap, str):
        changed = re.search(r"\((\d+) changed path\(s\)\)", recap)
        return "proposal" + (" · " + changed.group(1) + " files" if changed else "")
    return str(attempt.get("outcome") or "")


def _step_cells(step):
    """09R: a step's list row, every fact from that exact attempt's own evidence (DESIGN: facts bound to the
    attempt): WORKER from its provider-session record, STARTED from its attributed provider invocation, TOOK its
    measured provider time (or the invocation's); "—" where that evidence is absent, never an episode's or an
    offer's time and never the phase's current worker."""
    return _shown_cells(step) + [step["outcome"]]


def _shown_cells(step):
    """09U: a step's list row but its outcome, the exact strings shown (`display_key` keys its summary by them)."""
    attempt, head, phase = step["attempt"], step["head"] or {}, step["phase"]
    latest = step["key"] == phase["stage_id"]
    if attempt is None:
        return [str(step["number"]), step["label"], NONE, NONE, NONE, str(head.get("state") or phase["row_position"])]
    return [str(step["number"]), step["label"], str(attempt.get("worker") or NONE), _when((attempt.get("execution") or {}).get("started_at")) or NONE,
            _took(attempt), str(head.get("state") or phase["row_position"]) if latest else "ended"]


def _took(attempt):
    """09U (copilot 2026-12-24): TOOK as shown: what the attempt took; while it runs, to the minute (`1m05s` and
    `1m 5s` read `1m`; under a minute, `<1m`), so a running row changes once a minute, not every second."""
    took = attempt.get("duration")
    if took in (None, "time not measured", "duration unknown"):
        return NONE
    took = str(took)
    if (attempt.get("execution") or {}).get("running"):
        took = re.sub(r"\b(\d+m) ?\d+s\b", r"\1", took)
        took = re.sub(r"(?<![m\d] )(?<![m\d])\b\d+s\b", "<1m", took)
    return took


NONE = "—"       # 09R: a fact without its evidence


_INFO_CELLS = ["·", "Job information", "", "", "", "", ""]


def _step_widths(steps):
    """09R: each list column as wide as its widest cell (titles and the information row included), up to its
    most (`STEP_WIDTHS`); kept with the steps."""
    if steps and "widths" in steps[0]:
        return steps[0]["widths"]
    rows = [list(STEP_TITLES), _INFO_CELLS] + [one["cells"] for one in steps]
    widths = [min(cap, max(len(row[at]) for row in rows)) for at, cap in enumerate(STEP_WIDTHS)]
    if steps:
        steps[0]["widths"] = widths
    return widths


def _step_line(row, widths, columns):
    """09R: one list row as a line; a long cell is cut with `…`, the last cell takes the rest of the row."""
    return _cut("  ".join(_cut(row[at], widths[at]).ljust(widths[at]) for at in range(len(widths))) + "  " + row[-1], columns).rstrip()


def _section(title, pairs, columns):
    """09R: one pane section: its title, then `(depth, text)` lines wrapped by display cells, never cut."""
    return [title] + [line for depth, text in pairs for line in _authored(job_observation.visible_line(text), columns, "  " * (depth + 1))]


def _findings_pairs(attempt):
    """09R: a review attempt's findings, each numbered (`job_observation.finding_blocks`), or why they are not shown."""
    pairs = []
    for verdict in attempt.get("verdicts") or []:
        held = verdict.get("findings") or {}
        if held.get("text") is None:
            pairs.append((0, "Findings not shown: " + str(held.get("problem") or "not recorded")))
            continue
        for number, block in job_observation.finding_blocks(held["text"]):
            pairs += ([(0, "Finding %d" % number)] if number else []) + [(1, line) for line in block]
    return pairs


def _asked(view, held, step, steps):
    """09R: what the step was asked: a review, to judge its round's result (that result's report and the files it
    handed in); a later producer round, the corrections the previous round's review requested (its findings,
    numbered); otherwise the Job's brief."""
    how, source = _asked_from(step, steps)
    if how == "judge":
        files = [(1, "Attached: " + str(one["name"])) for one in (source["attempt"].get("report") or {}).get("files") or []]
        return [(0, "Judge the result of #%d %s (round %d):" % (source["number"], source["label"], step["round"]))] \
            + job_observation.attempt_sections(dict(source["attempt"], report=dict(source["attempt"].get("report") or {}, files=[])))[0][1] + files
    if how == "corrections":
        return [(0, "The corrections #%d %s requested (%s):" % (source["number"], source["label"], source["outcome"]))] \
            + [(depth + 1, text) for depth, text in _findings_pairs(source["attempt"])]
    brief = job_observation.job_identity_lines(view.document or {}, held[2])
    return [(0, line) for line in (brief[2:] or brief)]


def _asked_from(step, steps):
    """09U: THE step a step's Asked reads, `(how, step)`: a review judges its round's result ("judge", that
    producer step); a later producer round answers the previous round's review ("corrections", that review step);
    otherwise the Job's brief ("brief", None). The Asked lines and the pane's display key both read it."""
    attempt = step["attempt"]
    same = [one for one in steps if one["attempt"] and step["exchange"] is not None and one["exchange"] == step["exchange"]]
    if attempt and "verdicts" in attempt:
        judged = [one for one in same if one["round"] == step["round"] and "verdicts" not in one["attempt"]]
        if judged:
            return "judge", judged[-1]
    elif attempt and (step["round"] or 1) > 1:
        review = [one for one in same if one["round"] == step["round"] - 1 and "verdicts" in one["attempt"]]
        if review:
            return "corrections", review[-1]
    return "brief", None


def _step_title(step):
    """09R: a phase pane's title line: the step's number and label, then its head facts (`phase_head`) -- an earlier
    attempt's own round, time and worker, never its phase's latest. 09U: the pane's display key reads it too."""
    phase, head, attempt = step["phase"], step["head"], step["attempt"]
    if head and attempt and step["key"] != phase["stage_id"]:
        head = dict(head, state="ended", round=step["round"], worker=attempt.get("worker"),
                    elapsed=None if attempt.get("duration") == "time not measured" else attempt.get("duration"))
    elif head and attempt:
        head = dict(head, round=step["round"])     # the phase's head facts are its current attempt's
    return "#%d %s · %s" % (step["number"], step["label"], job_observation.phase_head(head) if head else phase["row_position"])


def _step_blocks(state, view, held, step, steps, columns, story):
    """09R: THE SELECTED PHASE IN FULL, as the Phases pane's sections: with `d`, exactly its diagnostic block
    (`_phase_block`); otherwise its head line and what it owes the owner, Asked, then its Result (`attempt_sections`:
    the report or verdict, each finding numbered, each attached file). Only this step's content is laid out."""
    phase, label = step["phase"], step["label"]
    if state.diagnostics:
        return [_phase_block(phase, True, columns, label=label, label_width=len(label))]
    title = _step_title(step)
    # The phase's reason and what it owes the owner are its current attempt's, never an earlier one's.
    first = _authored(job_observation.visible_line(title), columns) + (_phase_notes(phase, columns, "  ") if step["key"] == phase["stage_id"] else [])
    asked = _section("Asked", _asked(view, held, step, steps), columns)
    if phase.get("operation") == "host phase":
        return [first, asked]     # its notes are its result, above
    if step["attempt"] is None:
        # No attempt: why nothing is shown (`rounds_lines`: the rounds are unreadable, or nothing is handed in yet).
        return [first, asked, _section("Result", job_observation.rounds_lines(story, phase["stage_id"]), columns)]
    return [first, asked] + [_section(title, pairs, columns) for title, pairs in job_observation.attempt_sections(step["attempt"])]


class _Pane:
    """09R: a scrolled pane over sections of lines. A section is laid out only when the pane first needs it
    (`make(index)` with a `count`), or all at once on first need (`make()` without one)."""

    def __init__(self, make, count=None):
        self._make, self._count, self._made = make, count, {}

    @property
    def count(self):
        if self._count is None:
            self._made = {index: list(one) or [""] for index, one in enumerate(self._make())}
            self._count = len(self._made)
        return self._count

    def block(self, index):
        if index not in self._made:
            self._made[index] = list(self._make(index)) or [""]
        return self._made[index]


def _pane_end(pane, height):
    """09R: where the pane's last window starts, laying out only the sections in it."""
    left, index = max(1, height), pane.count - 1
    while index >= 0:
        size = len(pane.block(index))
        if size >= left:
            return (index, size - left)
        left, index = left - size, index - 1
    return (0, 0)


def _pane_clamp(pane, at, height):
    """09R: `at` inside the pane and no further than its last window, laying out only the sections it shows."""
    if not pane.count:
        return (0, 0)
    index = max(0, min(at[0], pane.count - 1))
    line = max(0, min(at[1], len(pane.block(index)) - 1))
    have, last = len(pane.block(index)) - line, index
    while have < height and last + 1 < pane.count:
        last += 1
        have += len(pane.block(last))
    return (index, line) if have >= height else min((index, line), _pane_end(pane, height))


def _pane_moved(pane, at, delta):
    index, line = at[0], at[1] + delta
    while line < 0 and index > 0:
        index -= 1
        line += len(pane.block(index))
    while index + 1 < pane.count and line >= len(pane.block(index)):
        line -= len(pane.block(index))
        index += 1
    return (index, max(0, line))


def _pane_window(pane, at, height):
    """09R: the `height` lines from `at`, and the (section, line) each one is."""
    lines, where, index, line = [], [], at[0], at[1]
    while len(lines) < height and index < pane.count:
        block = pane.block(index)
        for number in range(line, min(len(block), line + height - len(lines))):
            lines.append(block[number])
            where.append((index, number))
        index, line = index + 1, 0
    return lines, where


def _pane_find(pane, at, query, back):
    """09R: the next line below `at` (above, when `back`) holding `query` (any case), round the end:
    `((section, line), wrapped)`, or None when no line holds it. Sections are laid out as the sweep reaches them."""
    count = pane.count
    if not count or not query:
        return None
    if back:
        sweep = [(index, False) for index in range(at[0], -1, -1)] + [(index, True) for index in range(count - 1, at[0] - 1, -1)]
    else:
        sweep = [(index, False) for index in range(at[0], count)] + [(index, True) for index in range(0, at[0] + 1)]
    for index, wrapped in sweep:
        block = pane.block(index)
        for number in (range(len(block) - 1, -1, -1) if back else range(len(block))):
            place = (index, number)
            if (place < at if back else place > at) != wrapped and occurrences(block[number], query):
                return place, wrapped
    return None


NO_THREAD_SOURCE = "this status source has no thread reader; open the TUI with --instance"
NO_DISCUSSION_SOURCE = "this status source cannot read the Job's posts; open the TUI with --instance"
NO_JOB_POSTS = "this Run belongs to no Job, so it has no posts"


def _message_items(view, held):
    """09R: the Job's whole conversation, `(items, notes)`, made once per reading (`_kept`): the main-thread entries
    the Run inherits from its predecessors, its own (owner and worker messages, notes, rulings, answers) and each Work
    post (owner and worker posts, mail, split by `mail.post_parts`) as `{id, at, who, what, body}` in time order --
    `id` the message id a launch delivery names (a mail post's record's); `notes` says what could not be read yet."""
    return _kept("messages", (view.thread, view.discussion, view.thread_failure, view.discussion_failure, held[1]),
                 lambda: _message_items_of(view, held))


def _message_items_of(view, held):
    items, notes = [], []
    entry = lambda one, what="": dict(id=one.get("message_id"), at=str(one.get("recorded_at") or ""), who=str(one.get("author") or "unknown"),
                                      what=what + str(one.get("kind") or "message"), body=one.get("body"))
    if held[1].get("kind") != "work":
        if view.thread_failure:
            notes.append("Main thread unavailable: " + str(view.thread_failure))
        elif view.thread is None:
            notes.append("Reading the main thread…")
        else:
            items += [entry(one) for one in view.thread.get("entries") or ()]
    if view.discussion_failure:
        notes.append("Posts unavailable: " + str(view.discussion_failure))
    elif view.discussion is None:
        notes.append("Reading the Job's posts…")
    else:
        # 09W: a received message the Run never handled says so (the Run's mail hold, `mail.unhandled`).
        facts = held[2].get("mail") if held[1].get("kind") != "work" and isinstance(held[2], dict) else None
        unhandled = {one.get("message_id") for one in (facts.get("unhandled") or ()) if isinstance(one, dict)} if isinstance(facts, dict) else set()
        owed = _owed(view, held)
        states = _kept("mail states", (view.discussion,), lambda: _mail_states(view.discussion, owed), owed)
        items += [entry(one, "inherited from an earlier Run · ") for one in view.discussion.get("inherited") or ()]
        for post in view.discussion.get("posts") or ():
            body = str(post.get("body") or "")
            parts = _post_parts(post)
            what = (("mail from " if parts[0]["dir"] == "in" else "mail to ") + str(parts[0]["team"])) if parts else "post · " + str(post.get("thread"))
            if parts:
                what += states.get(parts[0]["message_id"], "")
            if parts and parts[0]["message_id"] in unhandled:
                what += " · not handled by this Run (holds READY)"
            items.append(dict(id=parts[0]["message_id"] if parts else post.get("operation_id"), at=str(post.get("recorded_at") or ""),
                              who=str(post.get("author") or "unknown"), what=what, body=parts[1] + "\n\n" + parts[2] if parts else body))
    return sorted(items, key=lambda one: one["at"]), notes


def _post_parts(post):
    """09R/09W: one post's mail parts (`mail.post_parts`), split once per content (`_kept`)."""
    from baton_v12 import mail
    body = str(post.get("body") or "")
    return _kept("post", (), lambda: mail.post_parts(post.get("thread"), body), post.get("operation_id"), hash(str(post.get("thread"))), hash(body))


def _owed(view, held):
    """09W: whether the Job shown owes its mail (`mail.owes`): the Jobs list, the Messages tab and `status` all say
    "for us" by the one policy."""
    from baton_v12 import mail
    return mail.owes(_works_of(view.document).get(job_identity(held)))


def _mail_states(discussion, owed=True):
    """09W: {message id: its words in the Messages tab} from the one conversation reading (`mail.threads`): its
    message id (what `mail send --reply-to` takes), its thread, whether it is for us (not answered yet), waiting for
    the other team, or answered (no turn on a closed Job), and whether it closes or reopens its thread."""
    from baton_v12 import mail
    words = {}
    for thread in mail.threads(discussion, _post_parts, owed=owed):
        for one in thread["messages"]:
            record = one["record"]
            ident = record["message_id"]
            state = ("for us" if ident in thread["for_us"] else "waiting for " + thread["team"] if ident in thread["waiting"]
                     else "answered")
            # A closed Job owes nothing (`mail.owes`): its messages name no turn; the thread goes on on another Job.
            words[ident] = (" · message " + ident + " · thread " + thread["thread_id"] + (" · " + state if owed else "")
                            + (" · closes the thread" if record["closes"] else "")
                            + (" · reopens the thread" if thread["reopened_by"] == ident else ""))
    return words


def _message_marks(items, steps):
    """09R/09U: THE phases each message met, derived once per reading for every message (`items`, in time order):
    `(marks, key)`, `marks[i]` being `(during, delivered)` -- each step `(number, kind)` whose evidenced execution
    (`execution`: from its attributed provider invocation's start to that invocation's end or the attempt's terminal
    record; open only while it has none) holds message i's time, and each step number whose launch delivery carried it
    (`delivered`, `mail_delivery.launch_delivered`). Nothing is inferred from episodes, offers or acceptance. The tag
    words (`_message_tag`) and the pane's display key (`key`) both read this one result."""
    def made():
        import bisect
        ats, marks = [one["at"] for one in items], [([], [], [], []) for _ in items]
        for one in steps:
            ran, number = (one["attempt"] or {}).get("execution"), one["number"]
            if ran:
                low = bisect.bisect_left(ats, str(ran["started_at"]))
                high = bisect.bisect_right(ats, str(ran["ended_at"])) if ran.get("ended_at") else len(ats) if ran.get("running") else low
                for at in range(low, high):
                    marks[at][0].append((number, one["phase"].get("kind") or one["phase"]["role"]))
            attempt = one["attempt"] or {}
            # 09W: each attempt's mail evidence -- carried at launch, published during its turn, handled by its catch-up.
            for place, member in ((1, "delivered"), (2, "published"), (3, "handled")):
                held = set(attempt.get(member) or ())
                for at, item in enumerate(items):
                    if item["id"] in held:
                        marks[at][place].append(number)
        marks = [tuple(tuple(one) for one in mark) for mark in marks]
        return marks, _content(marks)
    return _kept("message marks", (items, steps), made)


def _message_tag(mark):
    """09R: a message's phases in words, from its `_message_marks` entry: "during N · <kind>", "delivered to N"
    (at launch), 09W: "published to N" (during its turn), "handled by N" (its catch-up), else "between phases"."""
    during, delivered, published, handled = (tuple(mark) + ((), ()))[:4]
    return ", ".join(["during %d · %s" % one for one in during] + ["delivered to %d" % number for number in delivered]
                     + ["published to %d" % number for number in published]
                     + ["handled by %d" % number for number in handled]) or "between phases"


def _message_key(item):
    """09U: THE content key of one message as the Messages pane shows it (its block and the pane's identity)."""
    return (item["id"], item["at"], item["who"], item["what"], str(item["body"]))


def _message_block(item, number, mark, columns):
    """One message whole: its head (number, time, author, what it is, the phases it met: `mark`), then its body;
    laid out once per message, its phases, content and width (`_kept`), so a frame lays out only the messages it
    shows that are new."""
    def made():
        at = item["at"]
        when = at[:10] + " " + at[11:16] if len(at) >= 16 else at
        head = "#%d %s · %s · %s — %s" % (number, when, item["who"], item["what"], _message_tag(mark))
        lines = _authored(job_observation.visible_line(head), columns)
        for line in _body_lines(item["body"]):
            lines.extend(_authored(job_observation.visible_line(line), columns, "  "))
        return lines + [""]
    return _kept("message", (), made, number, columns, mark, hash(_message_key(item)))


def message_counts(view, held):
    """09R/0AF (owner 2026-12-24): the Messages tab's mail `{total, new, waiting}`: the published per-Job mail member
    the Jobs list's MAIL column reads (`_row_mail`, `work_views.mail_of`); the TUI counts no mail of its own. None
    without mail."""
    return _row_mail(view, held)


def _chosen(state, keys):
    """09R: the selected Phases list row: the Job's information (`_INFO`) when chosen or while no phase is
    selected (`settle` selects one on opening); else the selected phase's key."""
    return _INFO if state.info or state.stage_id is None else state.stage_id


def _pane_focus(state, held):
    """09R: True when a pane holds the keys: Messages, a Job without a Run, or a Run's phase pane after Enter."""
    return state.detail_tab == MESSAGES or held[1].get("kind") == "work" or state.focus == "pane"


def _detail_page(state, view, held, rows, columns, saying):
    """09R: THE layout of a Job's Details, read by the keys (`step`) and the paint (`_frame`) alike: the head
    (two-row header, notices, the Details tabs and, on a Run's Phases tab, its reason and summary), then the
    Phases list (its titles, a window of its rows, a rule) above the pane, or the pane alone."""
    seen = held[1]
    run = seen.get("kind") != "work"
    front = (seen.get("work_display") + " ") if seen.get("work_display") else ""
    title = front + seen["job_name"] + "   " + (job_observation.tui_job_headline(seen["labelled_headline"]) if run else seen["headline"])
    counts = message_counts(view, held)
    entries = [(key, name + (" " + work_views.mail_cell(counts) if ident == MESSAGES and counts else ""), ident) for key, name, ident in DETAIL_TABS]
    tabs, current, keys = _tabs(entries, state.detail_tab)
    head = _header(state, title, columns) + list(saying) + [_cut(tabs, columns)]
    page = {"tab row": len(head) - 1, "tab keys": keys, "pulse": (), "current": current, "keys": [], "list": [], "selected": None, "top": state.stage_top,
            "pane focus": _pane_focus(state, held), "field": "messages_at" if state.detail_tab == MESSAGES else "pane_at", "head": head}
    if counts and counts.get("new"):
        start = len(_tabs(entries[:1], None)[0])
        page["pulse"] = ((page["tab row"], start + 1, start + 1 + len(entries[1][0]) + 1 + len(entries[1][1])),)
    steps, story = _steps(view, held) if run else ([], None)
    page["keys"] = [one["key"] for one in steps]
    if state.detail_tab == MESSAGES:
        items, notes = _message_items(view, held)
        lead = [notes] if notes else []
        # 09U: the pane's display key -- each message (`_message_key`), the phases each met (`_message_marks`), the
        # notes and the width.
        marks, tagged = _message_marks(items, steps)
        page["pane content"] = (tagged, _kept("messages content", (items,), lambda: _content([_message_key(one) for one in items])), _content(lead), columns)
        page["pane"] = _Pane(lambda index: lead[index] if index < len(lead) else _message_block(items[index - len(lead)], index - len(lead) + 1, marks[index - len(lead)], columns),
                             len(lead) + len(items)) if lead or items else _Pane(lambda: [["No messages or posts on this Job yet."]])
    elif not run:
        page["pane"] = _Pane(lambda: [_work_details(view, held, columns)])
    if not run or state.detail_tab == MESSAGES:
        page["pane height"] = max(0, rows - len(head) - 1)
        return page
    extra = ([_cut("  " + seen["headline_reason"], columns)] if seen["headline_reason"] else []) \
        + [_cut("  " + seen["summary"] + " · Run age " + job_observation.job_age(held[2], view.observed_at), columns)]
    while extra and rows - len(head) - len(extra) - 1 < 2:
        extra.pop()             # a small screen keeps a phase row and a pane row: the summary goes first, then the reason
    head.extend(extra)
    by_key = {one["key"]: one for one in steps}
    entries = [_INFO] + _entries(page["keys"], state.stage_id, state.stage_at)
    chosen = _chosen(state, page["keys"])
    if chosen == _INFO:
        page["pane"] = _Pane(lambda: [_information(view, held, columns)])
    elif chosen in by_key:
        page["pane content"] = _phase_key(state, view, held, by_key[chosen], steps, story, columns)
        page["pane"] = _Pane(lambda: _kept("phase", (), lambda: _step_blocks(state, view, held, by_key[chosen], steps, columns, story), page["pane content"]))
    else:
        page["pane"] = _Pane(lambda: [[str(chosen) + ABSENT]])
    # Only the rows in the list's window are laid out; their cells and the columns' widths are made with the steps.
    widths = _step_widths(steps)
    room = rows - len(head) - 1
    listing = min(len(entries), max(1, (room - 2) * 2 // 5))
    decorated = room - listing - 2 >= 2
    height = room - listing - (2 if decorated else 0)
    if room <= 1:
        listing, height = (0, max(0, room)) if page["pane focus"] else (max(0, room), 0)
    elif height < 1:
        listing, height = room - 1, 1
    shown, at, top = _window([[key] for key in entries], entries.index(chosen) if chosen in entries else None, state.stage_top, listing)
    # Each row is formatted once per reading and width (`_kept`); a frame formats only rows not formatted yet.
    row = lambda key: _kept("row", (), lambda: _step_line(_INFO_CELLS if key == _INFO else by_key[key]["cells"], widths, columns - 2),
                            tuple(_INFO_CELLS if key == _INFO else by_key[key]["cells"]), tuple(widths), columns)
    shown = [("> " if key == chosen else "  ") + (row(key) if key == _INFO or key in by_key else str(key) + ABSENT) for key in shown]
    page.update(top=top, selected=(None if at is None else at + (1 if decorated else 0)), **{"pane height": height})
    rule = ("=" if page["pane focus"] else RULE) * columns
    titles = _kept("row", (), lambda: _step_line(list(STEP_TITLES), widths, columns - 2), tuple(STEP_TITLES), tuple(widths), columns)
    page["list"] = ([_cut("  " + titles, columns)] if decorated else []) + (shown if listing else []) + ([rule] if decorated else [])
    return page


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
        # Owner ruling 2026-12-24: a worker that shares a broker login says so, with every worker on it.
        for said in row.get("shared_login") or ():
            lines.extend(textwrap.wrap(said, width=max(20, columns), initial_indent="      ",
                                       subsequent_indent="        ", break_long_words=True, break_on_hyphens=False))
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
    pane_marks, detail_keys, pulse, marked = [], (), (), ()       # 09R: a Details pane's search matches, the tab keys and the blinking tab
    mail_cells = ()                                                 # 09W: the Job list's blinking MAIL cells (`_list_rows`)
    # 098: the team and project in every title, from this snapshot's instance catalog.
    state = dataclasses.replace(state, site=site_forms(snapshot.document), mail=mail_words(snapshot.document))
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
        return _composed(_header(state, "", columns) + ([_cut(state.retired, columns)] if state.retired else [])
                         + ["Loading first snapshot…"], LIST_KEYS, state, rows, columns)
    if view is None:
        view = listed(view_of(snapshot, state.project, state.archive), state)
    state = settle(state, view)
    if view.failure:
        return _composed(_header(state, "Project filter unavailable", columns) + saying + [_cut(view.failure, columns)], LIST_KEYS, state, rows, columns)
    if state.screen == THREAD:
        held = view.job(state.job_id)
        head = _header(state, "Main inbox | " + str(state.job_id), columns) + saying + [
                _cut("Read only; no acknowledgement. Use CLI to reply.", columns)]
        details = _thread_lines(view, columns) if held else [str(state.job_id) + ABSENT]
        height = rows - len(head) - 1
        top = max(0, min(state.thread_line, len(details) - height))
        body = details[top:top + height]
        state = dataclasses.replace(state, thread_line=top)
        at, keys = None, THREAD_KEYS
    elif state.screen == WORKERS:
        # 03T: read-only, from the same published snapshot the list reads.
        worker_line = job_observation.worker_header(snapshot.document or {})
        role_line = job_observation.worker_role_line(snapshot.document or {})
        head = _header(state, worker_line, columns) \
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
        # 083/09Q: the same counts in fewer cells, for a header row too narrow
        # for the whole words once the team and project have gone (`_word_rungs`).
        short = "%d Job%s · %d to decide" % (count, "" if count == 1 else "s", waiting)
        if work_count or 'work_read' in (snapshot.document or {}):
            title += ' · %d without a Run' % work_count
            short += ' · %d no Run' % work_count
        head = [*_header(state, (title, short), columns),
                *saying, _cut(project_views.filter_label(snapshot.document or {}, state.project) + "; Jobs: " + state.archive, columns)]
        head[-1] = _cut(head[-1] + '; ' + work_views.availability(snapshot.document or {}), columns)
        from baton_v12.job_manager.admission_drain import summary
        admission = job_observation.admission_header(snapshot.document or {}, summary(snapshot.document or {}))
        head.extend(_cut(line, columns) for line in admission)
        notices_at = len(head)      # 05S: where the temp-space notices go, once the rest of the head is known
        filter_at = notices_at - 1 - len(admission)
        if state.for_us:
            head.append(_cut("Mail: only the Jobs with new mail for us, whatever the labels (f shows every Job)", columns))
        elif state.labels:
            head.append(_cut(job_observation.visible_line(label_line(state.labels)), columns))
        if state.editing in ('search', 'labels'):
            head.append(_cut(('Search: ' if state.editing == 'search' else 'Labels (+include -exclude; regex, whole label): ') + state.draft, columns))
        elif state.query:
            head.append(_cut('Search: ' + state.query + ' — %d hits' % len(search_hits(view, state.query)), columns))
        blocks, selected, matches, mail_cells, own = _list_rows(state, view, columns)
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
            typed = list(range(notices_at, notices_at + bool(state.labels or state.for_us) + bool(state.editing in ('search', 'labels') or state.query)))
            give = filter_at if not typed else typed[0] if state.editing and len(typed) == 2 else typed[-1]
            head[give] = _cut(head[give], max(0, columns - len(folded))) + folded
        if view.jobs and rows - len(head) - 1 < 1 and head[-1] == RULE * columns:
            # 09Q: the two-row header took a row; when the list lacks just one
            # row, the rule under the column titles gives it back. (More head
            # lines than that -- admission, worker and role lines -- can still
            # fill a 60x8 screen; nothing else is dropped for the list.)
            head.pop()
        # W00P: blocks pair 1:1 with the entries `_list_blocks` painted, so the
        # armed Jobs' line indices follow from the block lengths alone. Only a
        # row the snapshot still has can carry the cue; the ABSENT line has no
        # status to have changed. 0AF: the cue is the row's own lines, not its detail sub-row.
        pulsing, line_at = [], 0
        present = {one[0] for one in view.jobs if job_identity(one) in blink}
        for index, job_id in enumerate(_entries(view.ids(), state.job_id, state.job_at)):
            if job_id in present:
                pulsing.extend(range(line_at, line_at + own[index]))
            line_at += len(blocks[index])
        unknown = _mail_state_unknown(snapshot) if state.for_us else None
        if not blocks:
            blocks = [["  mail unknown: " + unknown + " (f shows every Job)" if unknown is not None else
                       "  no Jobs with new mail for us (f shows every Job)" if state.for_us else "  no Jobs in this filter" if state.project else "  no Jobs in this snapshot" if snapshot.document is not None
                       else "  no snapshot has been read"]]
        body, at, top = _window(blocks, selected, state.job_top, rows - len(head) - 1)
        state = dataclasses.replace(state, job_top=top)
        keys = " Enter commit | Esc cancel | Backspace edit" if state.editing in ('search', 'labels') else TAB_KEYS + " n next | p previous | Esc clear | / edit | L labels | P project" if state.query else LIST_KEYS
    else:
        held = view.job(state.job_id)
        if held is None:
            head = _header(state, str(state.job_id) + ABSENT, columns) + saying + [""]
            body, at, top, keys = [], None, 0, ABSENT_KEYS
        else:
            # 09R: the Details tabs; only the shown window of the pane is laid out.
            # A notice's rows above the key line are reserved before the pane is placed (its match stays shown).
            page = _detail_page(state, view, held, rows - (len(_bottom(state, "", rows, columns)) - 1), columns, saying)
            head, body, top = page["head"], list(page["list"]), page["top"]
            at = page["selected"]
            field, shown, height = page["field"], page["pane"], page["pane height"]
            place = getattr(state, field)
            place = _pane_end(shown, max(1, height)) if place is None else _pane_clamp(shown, place, max(1, height))
            lines, _ = _pane_window(shown, place, height) if height > 0 else ([], [])
            if state.pane_query:
                pane_marks = [(len(body) + row, start, end) for row, line in enumerate(lines) for start, end in occurrences(line, state.pane_query)]
            body += lines
            run = held[1].get("kind") != "work"
            keys = PANE_KEYS % (PANE_ON_PHASES if run and state.detail_tab == PHASES else PANE_ELSEWHERE) if page["pane focus"] else DETAIL_KEYS
            detail_keys = tuple((page["tab row"], start, end) for start, end in page["tab keys"])
            pulse = page["pulse"]
            marked = ((page["tab row"],) + page["current"],) if page["current"] else ()
            state = dataclasses.replace(state, **({field: place} if getattr(state, field) is not None else {}))
        state = dataclasses.replace(state, stage_top=top)
    bottom = _bottom(state, keys, rows, columns)
    lines = (head + body)[:max(0, rows - len(bottom))]
    lines += [""] * (rows - len(bottom) - len(lines))
    lines += bottom
    highlights = tuple((len(head) + row - top, start, end) for row, start, end in matches
                       if top <= row < top + len(body)) if state.screen == LIST else tuple(
                       (len(head) + row, start, end) for row, start, end in pane_marks if len(head) + row < rows - len(bottom))
    blinking = tuple(len(head) + row - top for row in pulsing
                     if top <= row < top + len(body)) if state.screen == LIST else ()
    if state.screen == LIST:
        pulse = tuple((len(head) + row - top, start, end) for row, start, end in mail_cells
                      if top <= row < top + len(body) and len(head) + row - top < rows - len(bottom))
    return Frame(tuple(lines[:rows]), (len(head) + at if at is not None else None), state, highlights,
                 blinking, keys=detail_keys, pulse=pulse, current=marked)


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
    discussion_work: object = None  # 09R: (Job's Work, its current Run or None) whose posts this display carries
    discussion: object = None
    discussion_failure: object = None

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
             rounds_source=None, rounds_job=None, discussion_source=None, discussion_work=None):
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
                raise ValueError(NO_THREAD_SOURCE)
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
    if discussion_work is not None:
        # 09R: the selected Job's threads and posts, for its Messages tab; a failure is said there.
        try:
            if discussion_source is None:
                raise ValueError(NO_DISCUSSION_SOURCE)
            discussion = copy.deepcopy(discussion_source(*discussion_work))
            if discussion.get("work_id") != discussion_work[0]:
                raise ValueError("the posts reader returned a different Job")
            display = dataclasses.replace(display, discussion_work=discussion_work, discussion=discussion)
        except Exception as exc:
            said = str(exc) if str(exc) == NO_DISCUSSION_SOURCE else type(exc).__name__ + ": " + str(exc)
            display = dataclasses.replace(display, discussion_work=discussion_work, discussion_failure=said)
    results.put(display)


class Session:
    """UI-owned navigation and completed displays, with one background read."""

    def __init__(self, source, *, clock=time.monotonic, wall=time.time, interval=INTERVAL_SECONDS, project=None, archive="visible", max_snapshot_bytes=job_viewer.MAX_SNAPSHOT_BYTES, version="", retired="", host=None):
        self.thread_source = getattr(source, "read_thread", None)
        self.objective_source = getattr(source, "read_objective", None)
        self.rounds_source = getattr(source, "read_rounds", None)
        self.discussion_source = getattr(source, "read_discussion", None)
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
        view = listed(view, self.state)
        if self.state.screen not in (THREAD, DETAIL):
            return view
        read = {}
        if self.thread_source is None:
            # No reader (now): never a thread an earlier reader returned.
            read.update(thread_failure=NO_THREAD_SOURCE)
        elif self._display.thread_job is not None and self._display.thread_job == self.state.job_id:
            read.update(thread=self._display.thread, thread_failure=self._display.thread_failure)
        if self.state.screen == THREAD:
            return dataclasses.replace(view, **read)
        # 09R: the Messages tab's posts and main thread: this Job's, or why they cannot be read.
        if self.discussion_source is None:
            read.update(discussion_failure=NO_DISCUSSION_SOURCE)
        elif self._discussion_wanted() is None:
            read.update(discussion_failure=NO_JOB_POSTS)
        elif self._display.discussion_work is not None and self._display.discussion_work == self._discussion_wanted():
            read.update(discussion=self._display.discussion, discussion_failure=self._display.discussion_failure)
        if self.rounds_source is None:
            read.update(rounds_failure=NO_ROUNDS_SOURCE)
        elif self._display.rounds_job is not None and self._display.rounds_job == self.state.job_id:
            read.update(rounds=self._display.rounds, rounds_failure=self._display.rounds_failure)
        return dataclasses.replace(view, **read)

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
                                              self._thread_wanted(), self.objective_source, self._objective_wanted(),
                                              self.rounds_source, self._rounds_wanted(),
                                              self.discussion_source, self._discussion_wanted()),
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
        if self._thread_wanted() is not None and self._display.thread_job != self._thread_wanted():
            self.read_at = None  # selected while the previous single-flight read was in progress
        if self._discussion_wanted() is not None and self._display.discussion_work != self._discussion_wanted():
            self.read_at = None  # 09R: Details opened on another Job while a read was in flight; read its posts now
        wanted = self._objective_wanted()
        if wanted is not None and self._display.objective_work != wanted:
            self.read_at = None  # 08B: Details opened on a summarized Job; read its full objective now
        if self._rounds_wanted() is not None and self._display.rounds_job != self.state.job_id:
            self.read_at = None  # 094: Details opened on another Run while a read was in flight; read its rounds now
        return True

    def _thread_wanted(self):
        """The Run whose main thread is read: the selected one in its main inbox, and (09R) on its Details, for
        the Messages tab."""
        if self.state.screen == THREAD or (self.state.screen == DETAIL and self.thread_source is not None
                                           and self.state.job_id is not None and not isinstance(self.state.job_id, tuple)):
            return self.state.job_id
        return None

    def _discussion_wanted(self):
        """09R: `(work_id, run)`: the Job whose threads and posts the Details need (its Messages tab and their count)
        and, for a Run, that Run (its inherited guidance and inbox evidence), when the source can read them; None
        otherwise."""
        if self.discussion_source is None or self.state.screen != DETAIL or self.state.job_id is None:
            return None
        held = self._display.view(self.state.project, self.state.archive).job(self.state.job_id)
        if held is None:
            return None
        key, seen, record = held
        if isinstance(key, tuple):
            return key[1], None
        work = job_archive.run_work(record) or seen.get("work_id")
        return None if work is None else (work, key)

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
        view = listed(self._display.view(project, self.state.archive), self.state)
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
                elif self.state.editing == 'find':
                    # 09R: a pane search commits and goes to its first match below the window.
                    query = self.state.draft
                    self.state = dataclasses.replace(self.state, editing='', draft='', pane_query=query, pane_match=None)
                    if query:
                        self.state = self._step('next', page)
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
        elif name is not None:
            self.state = self._step(name, page)
        if self.state.screen == THREAD and previous_screen != THREAD:
            self.read()
        elif self.state.screen == DETAIL and previous_screen != DETAIL and (
                self._objective_wanted() is not None or self._rounds_wanted() is not None
                or self._discussion_wanted() is not None or self._thread_wanted() is not None):
            self.read()
        return self.state

    def _step(self, name, page):
        """One key through `step`, at the size last painted."""
        return step(self.state, name, self.view, page=page, rows=self.rows, columns=getattr(self, "columns", None),
                    spare=(0 if banner(self.snapshot, self.clock(), self.wall()) else 1) - (1 if self.state.retired else 0))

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


_NAMED = {"?": "help", "i": "inbox", "d": "diagnostics", ":": "command", "/": "search", "L": "labels", "f": "for-us", "P": "project-filter", "a": "archive-filter", "p": "filter", "k": "up", "j": "down", "g": "g", "G": "end", "n": "next", "r": "read",
          "q": "quit", "\n": "open", "\r": "open", "l": "open", "h": "back", "\t": "complete",
          "\x1b": "back", "\x7f": "back", "\x08": "back", "\x03": "quit",
          # 09R: the tab keys, and the vim keys of a focused pane (`step` gives g and Ctrl-d/Ctrl-u their list meanings elsewhere).
          "J": "jobs", "W": "workers", "m": "messages", "1": "tab-1", "2": "tab-2", "N": "previous", "]": "next-section",
          "[": "previous-section", "\x04": "half-down", "\x15": "half-up", "\x06": "pgdn", "\x02": "pgup"}


def key_name(code, curses=None):
    """A terminal key code as one of this program's key names, or None."""
    if curses is not None:
        special = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_PPAGE: "pgup",
                   curses.KEY_NPAGE: "pgdn", curses.KEY_HOME: "home", curses.KEY_END: "end",
                   curses.KEY_ENTER: "open", curses.KEY_RIGHT: "open", curses.KEY_LEFT: "back",
                   curses.KEY_BACKSPACE: "back", getattr(curses, "KEY_BTAB", -2): "back-tab"}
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
    try:
        reverse = bool(terminal.termattrs() & terminal.A_REVERSE)
    except (AttributeError, terminal.error):
        reverse = True  # what the terminal supports is unknown: the ordinary reverse video
    if painted.tab and painted.lines and painted.tab[1] <= cells(fit_cells(painted.lines[0], columns)):
        # 083: the current view's tab in reverse video; a terminal without
        # that attribute gets it marked plainly, in capitals, same width.
        start, end = painted.tab
        name = painted.lines[0][start:end]
        try:
            screen.addstr(0, start, name if reverse else name.upper(), (terminal.A_REVERSE if reverse else terminal.A_NORMAL) | row_attribute(terminal, 0, painted))
        except terminal.error:
            pass
    for row, start, end in painted.current:
        try:
            screen.addstr(row, start, painted.lines[row][start:end], terminal.A_REVERSE | row_attribute(terminal, row, painted))
        except terminal.error:
            pass
    reversed_tabs = (([(0,) + tuple(painted.tab)] if painted.tab else []) + list(painted.current)) if reverse else []
    for row, start, end in painted.pulse + painted.keys:
        # 09R: each tab's key bold and underlined; the Messages tab blinking while it has new mail. 09W: the offsets
        # index the line's characters; the screen column is the display cells before them (a wide name before a
        # Job's MAIL cell).
        if row < len(painted.lines) and cells(painted.lines[row][:end]) <= cells(fit_cells(painted.lines[row], columns)):
            try:
                screen.addstr(row, cells(painted.lines[row][:start]), painted.lines[row][start:end], (terminal.A_BOLD | terminal.A_UNDERLINE if (row, start, end) in painted.keys
                                                                       else terminal.A_BLINK) | row_attribute(terminal, row, painted)
                              | (terminal.A_REVERSE if any(one == row and first <= start < last for one, first, last in reversed_tabs) else 0))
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

    # 07J: every page header ends row 1 with exactly what `--version` prints, read once here.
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
            if (painted.lines, painted.selected, painted.highlights, painted.blinking, painted.tab, painted.keys, painted.pulse, painted.current) != shown:
                paint(screen, painted, columns, curses)
                shown = (painted.lines, painted.selected, painted.highlights, painted.blinking, painted.tab, painted.keys, painted.pulse, painted.current)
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
            session.key(key_name(code, curses), page=max(1, rows - HEADER_ROWS - 5))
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
