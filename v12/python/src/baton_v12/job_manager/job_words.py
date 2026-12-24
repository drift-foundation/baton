"""085 (owner 2026-12-20, finding D46): THE ONE argv words of the Job commands that redo a Job's work.

`job replace-run` reruns the same text, acceptance and source (DESIGN JR-2) and `job schedule` starts only a Job
with no Run, so new text or a newer base after a cancelled or failed Run is a new Job that says "supersedes <old
id>", the old one then finished naming it: the supported path, not a workaround (docs/STACK.md, "Redo work in a new Job").

Each builder returns the words after the installed executable, `--instance` included, so a printed command acts on
the instance that refused. `successor_exits` carries them as structured exits (`label`, argv `command`, `text`,
`fill`) for the installed refusal printer (`tools.command_errors.exit_lines`); nothing here writes a command into
prose.
"""
from .. import command_line
from ..exits import exit as _exit, refusal as _refusal

# `job finish --message` closes the old Job satisfied-elsewhere with this rationale, so it names its successor.
SUPERSEDED = "Superseded by <new-job>"
SUCCESSOR = ('new text or a newer base is a new Job: create one that says "supersedes <old id>", then finish this Job naming it '
             '(docs/STACK.md, "Redo work in a new Job"); `job replace-run` reruns only the same text, acceptance '
             'and source')


def replace_run(job, run, selector, *, request, reason, tier=None):
    """`job replace-run J --expect-run R`: a new Run of Job `job` on the same text, acceptance and source."""
    return ["job", "replace-run", job, "--instance", selector, "--expect-run", run, "--request-id", request,
            "--reason", reason, *(["--tier", tier] if tier is not None else [])]


def cancel_run(job, run, selector, *, reason):
    """`job cancel J --run R`: cancel exactly Run `run` of Job `job` (never "the current Run")."""
    return ["job", "cancel", job, "--run", run, "--instance", selector, "--reason", reason]


def candidate(job, selector, *, diff, draft=False):
    """`job candidate J --diff FILE [--draft]`: write the accepted (DRAFT: the latest unaccepted) candidate's diff."""
    return ["job", "candidate", job, "--instance", selector, "--diff", diff, *(["--draft"] if draft else [])]


def finish(job, selector, *, message):
    """`job finish J --message TEXT`: record the Job's outcome and archive it (every Run terminal)."""
    return ["job", "finish", job, "--instance", selector, "--message", message]


def create(selector, *, title, objective, request):
    """`job create`: one parked Job."""
    return ["job", "create", "--instance", selector, "--title", title, "--objective", objective, "--request-id", request]


def word_exit(label, words, text):
    """THE ONE exit of an installed command's WORDS (`baton_v12.exits.exit`): its argv, and its `<placeholder>` words
    as `fill`, so a reader prints it as a template, never as runnable as shown."""
    return _exit(label, command_line.argv(words), text, command_line.fill_of(words))


def successor_exits(job, selector, run=None):
    """The exits that redo Job `job`'s work: with `run` (its CURRENT Run) the same-text rerun first, then creating
    the Job that supersedes it and finishing this one naming it. Words to replace are `<placeholder>`s, declared as `fill`."""
    one = word_exit
    exits = []
    if run is not None:
        exits.append(one("rerun", replace_run(job, run, selector, request="<new-uuid>", reason="<reason>"),
                         "rerun the same text, acceptance and source once Run " + run + " has ended"))
    exits.append(one("supersede", create(selector, title="<title>", objective="<objective> (supersedes " + job + ")",
                                         request="<new-uuid>"),
                     "redo it with new text or a newer base: create the new Job, whose objective says it supersedes " + job))
    exits.append(one("finish", finish(job, selector, message=SUPERSEDED),
                     "then finish Job " + job + " (every Run terminal); it closes satisfied-elsewhere with this message, "
                     "which names the new Job"))
    return exits


def successor_refusal(said, job, selector, run=None):
    """A precondition refusal: `said`, the D46 rule, and `successor_exits` as data."""
    return _refusal("refused", "precondition", said + "; " + SUCCESSOR, successor_exits(job, selector, run))
