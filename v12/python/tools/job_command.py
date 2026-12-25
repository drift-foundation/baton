"""`baton-v12-stack job VERB J` -- the Job noun (01L slice S6b).

Every row whose new spelling starts with `job` in tools/cli_renames.py is
served here. J is the positional right after the verb: an exact display ID
(`0AB`) or the full `<8 hex>-W<n>` identity, resolved in the Authority the
command names (`--instance`, or `--authority-store`/`--authority-uuid` for
the verbs whose owning parser takes those). Names are never identifiers.

How the owning parser receives J is the row's `slot`:

* `work`  -- the resolved full Work ID, as `--work`;
* `run`   -- the Job's CURRENTLY SELECTED Run, as `--job`. The selection is
  read once and pinned (revision and Run); the pin is checked again
  immediately before the owning act, which itself acts on that exact Run, so a
  concurrent replacement refuses instead of retargeting the effect;
* `edge`  -- J is checked to own the `--edge` named;
* `pin`   -- the composite `job close` below.

The owning parsers keep their wire operands (`--work`, `--job R`): retained
request documents and receipts written under the old spellings replay
unchanged, because the same owning call receives the same operands.
"""
import argparse
import contextlib
import io
import json
import shlex
import sys
import uuid

from baton_v12 import exits
from tools import cli_renames, command_errors, item_selector

# Operands a composition supplies itself; hidden from the new leaf's help.
_SUPPLIED = {("job", "schedule"): {"--work", "--authority", "--control", "--statement"},
             ("job", "create"): {"--work"}}
# The owning parser's subcommand path, when it is not the row's words.
_HELP_PATH = {("job", "schedule"): ("start-work",)}


def _refuse(message):
    raise command_errors.CommandRefusal(message)


def _named(row):
    named = dict(row.extra)
    return list(named.pop("words", ())), named


def _opened(rest):
    """(read-only Authority, instance context or None) the operands select."""
    from baton_v12.authority import Authority
    place, _ = cli_renames._take(rest, "--instance")
    if place:
        from tools import instance
        path = instance.selector_path(place)
        selector = instance.read(path)
        places = instance.layout(selector["destination"])
        return (Authority.open_readonly(places["authority_store"], expected_authority_uuid=selector["authority_uuid"]),
                dict(selector, path=path, authority_store=places["authority_store"]))
    store, _ = cli_renames._take(rest, "--authority-store")
    if store:
        expected, _ = cli_renames._take(rest, "--authority-uuid")
        return Authority.open_readonly(store, expected_authority_uuid=expected), None
    _refuse("a Job action needs the instance that owns the Job: add --instance <instance.json>")


def run(row, rest):
    """Serve one `job` row; 07U: a command that schedules a Run is held to name its template (`required_template`),
    checked by the creation after its owning parser has accepted the command line."""
    from tools import job_manager
    if row.new == ("job", "create") and "--schedule" in rest:
        command = ["job", "create", "--schedule", *[word for word in rest if word != "--schedule"]]
    elif row.new == ("job", "schedule"):
        command = ["job", "schedule", *rest]
    else:
        return _run(row, rest)
    from tools import pool
    said = " ".join(command[:3] if command[1] == "create" else command[:2])
    token = job_manager.SCHEDULING_COMMAND.set((said, lambda added: pool.template(command, added)))
    try:
        return _run(row, rest)
    finally:
        job_manager.SCHEDULING_COMMAND.reset(token)


def _run(row, rest):
    """Serve one `job` row: resolve and pin J, recheck, call the owning parser."""
    words, named = _named(row)
    said = cli_renames.spelled(row.new)
    if any(word in ("-h", "--help") for word in rest):
        return _help(row)
    if row.new[0] == "run":
        return _run_verb(row, words, named, rest, said)
    if row.new == ("job", "create"):
        if "--schedule" not in rest:
            # 015: a parked Job, no Run; `job schedule J` starts it later.
            from tools import job_capture_command, job_finish
            return job_capture_command.create_main(job_finish.with_own_instance(rest), prog=said)
        rest = [word for word in rest if word != "--schedule"]
    if row.new in (("job", "label"), ("job", "unlabel")):
        # 05O review R4: the selector combination is checked BEFORE the
        # instance is defaulted or anything is opened.
        _label_selection(said, rest)
    if row.new in (("job", "revise"), ("job", "cancel"), ("job", "replace-run"), ("job", "label"), ("job", "unlabel"), ("job", "progress")):
        # 05F: --instance is optional here too; it defaults to the command's own instance.
        # 05H: and for `job replace-run`, the second half of the printed correction exit.
        # 05O: and for `job label`/`job unlabel`, which then act as the instance owner.
        from tools import job_finish
        rest = job_finish.with_own_instance(rest)
    if row.slot is None:
        return cli_renames.resolve(row)(words + rest, **named)
    for flag in ("--work", "--job"):
        if any(word == flag or word.startswith(flag + "=") for word in rest):
            _refuse("`" + said + "` takes the Job as its first operand (J), not " + flag + ": use `" + said + " J ...`"
                    + ("; a Run identity is never a Job identity" if flag == "--job" else ""))
    if row.handler.startswith(("tools.job_finish:", "tools.job_rounds:")):
        # 059: these take only J; the instance defaults to the command's own (094: and `job rounds`).
        from tools import job_finish
        rest = job_finish.with_own_instance(rest)
    if row.slot == "work?" and (not rest or rest[0].startswith("-")):
        return cli_renames.resolve(row)(words + rest, **named)
    if not rest or rest[0].startswith("-"):
        _refuse("`" + said + "` needs the Job ID first: `" + said + " J ...` (a display ID such as 0AB, or the full "
                "<8 hex>-W<n> identity). List Jobs with `" + cli_renames.spelled(["status", "--instance", "<instance.json>"]) + "`")
    item, rest = rest[0], rest[1:]
    # 09K (owner 2026-12-23): every J verb runs on this command's own instance when none is named, resolved before
    # the Job is looked up; a command with none of its own is refused by `_opened`, naming --instance.
    from tools import job_finish
    rest = job_finish.with_own_instance(rest, required=False)
    opened, selector = _opened(rest)
    if item_selector.looks_like_run(item) and selector is not None:
        owner = cli_renames._job_of_run(["--instance", selector["path"]], item)
        if owner:
            _refuse(item + " is a Run identity, and `" + said + "` takes a Job ID; that Run belongs to Job " + owner
                    + ": retry with `" + cli_renames.spelled([*row.new, owner]) + " ...`")
    if row.new == ("job", "status"):
        # 05U round 4 (U3): the status leaf reads the Run selection itself and reports one it cannot read as
        # UNKNOWN with where to look; refusing here would hide the rest of the recovery view. Nothing is pinned.
        with opened as authority, _selector_refusals():
            unread = item_selector.unread_selection(authority, item)
        if unread is not None:
            return cli_renames.resolve(row)(words + rest + [row.flag or "--work", unread], **named)
        opened, selector = _opened(rest)
    with opened as authority, _selector_refusals():
        pin = item_selector.job(authority, item)
        if row.slot == "pin":
            if selector is None:
                _refuse("`" + said + "` needs the instance that owns the Job: add --instance <instance.json>")
            return cli_renames.resolve(row)(pin, rest, authority=authority, selector=selector)
        if row.new == ("job", "satisfied-elsewhere"):
            # 06H: a display-ID Job citation records its canonical ID.
            rest = cited_job(authority, pin, [*row.new, item, *rest], "--evidence-reference", selector=selector)[3:]
            # 07H: and it closes the Job only when every Run is terminal.
            _require_terminal_runs(pin, selector or _selector_of(rest), "closed satisfied-elsewhere")
        if row.slot in ("work", "work?"):
            argv = words + rest + [row.flag or "--work", pin.work_id]
        elif row.slot == "run":
            explicit, rest = cli_renames._take(rest, "--run")
            runs = runs_of(pin, selector) if selector is not None else dict(stage=[], host=[], open_host=[])
            if explicit is None and len(runs["open_host"]) > 1:
                # 07D: several open host Runs refuse like one, naming end-host-run and close, not only --run choices.
                _host_run_refusal(pin, runs["open_host"], row.new, selector, others=runs["stage"], authority=authority)
            selected = current_run(pin, selector, verb=row.new, explicit=explicit, authority=authority)
            if selected is None:
                _refuse("Job " + (pin.display_id or pin.work_id) + " has no Run yet, so `" + said + "` has nothing to act on; "
                        "schedule its first Run with " + _schedule_line(pin.display_id or pin.work_id, "<instance.json>"))
            if selected in runs["host"]:
                _host_run_refusal(pin, [selected], row.new, selector, others=runs["stage"], authority=authority)
            argv = words + rest + ["--job", selected]
            if row.new == ("job", "record-integration"):  # 0A8: it closes this Job, as resolved here
                named = dict(named, job=pin.display_id or pin.work_id)
        else:
            edge, _ = cli_renames._take(rest, "--edge")
            if edge:
                from baton_v12.authority import Refusal
                try:
                    owner = authority.prerequisite_edge(edge).get("work_id")
                except Refusal as refusal:
                    _refuse(str(refusal) + "; list Job " + item + "'s edges with `"
                            + cli_renames.spelled(["job", "prerequisites", item]) + " --instance <instance.json>`")
                if owner != pin.work_id:
                    _refuse("prerequisite edge " + edge + " belongs to Job " + str(authority.work_display_id(owner) or owner)
                            + ", not " + item + "; nothing was removed")
            argv = words + rest
        # The selection read above is the one this act was decided on.
        # 05Q (owner ruling 2026-12-16, review r6): `job revise` and `job replace-run` authenticate the owner and
        # match their whole request BEFORE any selection check, so a completed request replays whatever the
        # selection became since; they check the selection themselves (still parked; --expect-run), for a NEW action only.
        if row.new not in (("job", "revise"), ("job", "replace-run")):
            item_selector.recheck(authority, pin)
    return cli_renames.resolve(row)(argv, **named)


def _label_selection(said, rest):
    """05O: `--instance` alone, `--authority-store` with `--authority-uuid`,
    or neither (the command's own instance); anything else names what is
    wrong and a runnable help line, before any default or open."""
    given = command_errors.flags_given(rest, ("--instance", "--authority-store", "--authority-uuid"))
    helped = command_errors.command_text([*said.split()[1:], "--help"])
    if "--instance" in given and given - {"--instance"}:
        _refuse(" ".join(said.split()[1:]) + " names the Authority twice, by --instance and by " + " and ".join(sorted(given - {"--instance"}))
                + "; give --instance alone or --authority-store with --authority-uuid; see `" + helped + "`")
    if len(given & {"--authority-store", "--authority-uuid"}) == 1:
        [present] = given & {"--authority-store", "--authority-uuid"}
        missing = "--authority-uuid" if present == "--authority-store" else "--authority-store"
        _refuse(" ".join(said.split()[1:]) + " was given " + present + " without " + missing + "; name both, or --instance alone; see `"
                + helped + "`")


def _schedule_line(job, selector):
    """080 (review r1 C-e): `job schedule J`, built once (`templates.schedule_words`, its template included)."""
    from baton_v12.job_manager import templates
    return command_errors.shown(templates.schedule_words(job, selector))


def required_template(said, again, place):
    """07U (owner ruling 2026-12-19): THE TEMPLATE IS REQUIRED, no default anywhere. The refusal of the operator's
    command `said` scheduling a Run naming no --template, before anything is retained: it carries the same command
    (`again(added)` -> (argv, fill)) with each template the instance's workers serve
    (`creation_ports.served_templates`), or a template to fill when they serve none."""
    from baton_v12.job_manager import templates
    from baton_v12.worker_manager.integration_retirement import _exit
    served = []
    if place:
        from baton_v12.contracts import ContractRefusal
        from tools.creation_ports import BindingRefusal, DeploymentDerivation, served_templates
        try:
            served = served_templates(DeploymentDerivation(place).held())
        except (BindingRefusal, ContractRefusal, OSError, ValueError):  # no readable pool: a template to fill
            served = []
    names = [templates.short_name(one) for one in served]
    refused = command_errors.CommandRefusal(
        "`" + said + "` names its job template with --template; there is no default. "
        + ("This instance's workers serve " + ", ".join(names) if names else "No template is served by every role of "
           "this instance's workers yet: `pool add-worker` composes (or rebuilds) a worker for the template it "
           "names") + "; nothing was created or scheduled")
    if not names:
        argv, fill = again(["--template", "<template>"])
        return exits.attach(refused, [_exit("Template", argv, "the same command naming a template", fill)])
    return exits.attach(refused, [_exit("Template " + name, again(["--template", name])[0], "the same command on " + name)
                                  for name in names])


def _last(words, flag):
    """(index, value) of FLAG's LAST `flag V` / `flag=V` -- the one argparse keeps -- or (None, None)."""
    found = (None, None)
    for index, word in enumerate(words):
        if word == flag and index + 1 < len(words):
            found = (index + 1, words[index + 1])
        elif word.startswith(flag + "="):
            found = (index, word.split("=", 1)[1])
    return found


def _replaced(words, flag, value):
    """`words` with FLAG's effective (last) value replaced by `value`."""
    index, _ = _last(words, flag)
    out = list(words)
    out[index] = value if out[index - 1] == flag and not out[index].startswith(flag + "=") else flag + "=" + value
    return out


def cited_job(authority, pin, words, flag, *, selector):
    """06H: a `work` delivery citation names a Job as every job verb does. A
    display ID (04J) in the flag's effective (last, as argparse reads it) value
    is resolved here, once, and REPLACED in the argv by the canonical
    <8 hex>-W<n> identity; from there on the command is exactly the one typed
    with the full ID. A full ID is left unchanged. A display ID that names no
    Job of this Authority, or names the Job being closed, refuses before
    anything is recorded, carrying `job list` (with the owner's own selection)
    and the retry template as argv."""
    from baton_v12.contracts import ContractRefusal
    from baton_v12.worker_manager.integration_retirement import _exit
    kind = _last(words, "--evidence-kind")[1] or ("main-commit" if flag == "--evidence" else None)
    reference = _last(words, flag)[1]
    if kind != "work" or reference is None or item_selector._FULL_JOB.match(reference):
        return words
    # Every carried selector is printed attached (`--flag=VALUE`), so a dash-leading path replays.
    selectors = ("--instance", "--authority-store", "--authority-uuid")
    place = _last(words, "--instance")[1]
    chosen = [one + "=" + str(_last(words, one)[1]) for one in (selectors[:1] if place else selectors[1:])]
    listing = _exit("list", command_errors.installed_argv(["job", "list", *chosen]), "list the Jobs of this Authority with their IDs")
    typed, index = _replaced(words, flag, "<Job ID>"), 0
    attached = []
    while index < len(typed):
        if typed[index] in selectors and index + 1 < len(typed):
            attached.append(typed[index] + "=" + typed[index + 1])
            index += 2
        else:
            attached.append(typed[index])
            index += 1
    retry = _exit("retry", command_errors.installed_argv(attached),
                  "rerun naming the Job that delivered it, by display ID or full ID", ["<Job ID>"])
    try:
        cited = item_selector.job(authority, reference).work_id
    except ContractRefusal as refusal:
        refused = command_errors.CommandRefusal(flag + " " + reference + " names no Job of this instance (" + refusal.message
                                                + "); nothing was closed")
        raise exits.attach(refused, [listing, retry]) from None
    if cited == pin.work_id:
        refused = command_errors.CommandRefusal(flag + " " + reference + " is Job " + cited + ", the Job being closed; a "
                                                "satisfied-elsewhere citation names the other Job that delivered it; nothing was closed")
        raise exits.attach(refused, [listing, retry])
    return _replaced(words, flag, cited)


@contextlib.contextmanager
def _selector_refusals():
    """J resolution and the pin check refuse like any other usage refusal (exit 2), keeping the commands
    the refusal carries as data (07W: e.g. the cleanup guard's `run settle-attempt`)."""
    from baton_v12.contracts import ContractRefusal
    try:
        yield
    except ContractRefusal as refusal:
        raise command_errors.relayed(refusal, refusal.message) from None


@contextlib.contextmanager
def _run_stores(rest):
    """(Authority or None, Run store or None, instance selector or None) for
    validating R, read-only, from the operands the owning parser takes."""
    from baton_v12.authority import Authority
    from baton_v12.job_manager import JobStore
    from tools.job_manager import _utc_clock
    place, _ = cli_renames._take(rest, "--instance")
    with contextlib.ExitStack() as stack:
        if place:
            from tools import instance
            path = instance.selector_path(place)
            selector = instance.read(path)
            places = instance.layout(selector["destination"])
            authority, jobs = stack.enter_context(instance.read_stores(selector, incarnation="run-selector", clock=_utc_clock()))
            yield authority, jobs, dict(selector, path=path, authority_store=places["authority_store"])
            return
        store = cli_renames._take(rest, "--store")[0] or cli_renames._take(rest, "--jobs")[0]
        uuid_, _ = cli_renames._take(rest, "--authority-uuid")
        authority_store, _ = cli_renames._take(rest, "--authority")
        authority = (stack.enter_context(Authority.open_readonly(authority_store, expected_authority_uuid=uuid_))
                     if authority_store and uuid_ else None)
        jobs = (stack.enter_context(JobStore.open_readonly(store, authority_uuid=uuid_, incarnation="run-selector", clock=_utc_clock()))
                if store and uuid_ else None)
        yield authority, jobs, None


def _run_verb(row, words, named, rest, said):
    """Serve one `run` row: R first, validated through item_selector.run."""
    if any(word == "--job" or word.startswith("--job=") for word in rest):
        _refuse("`" + said + "` takes the Run as its first operand (R), not --job: use `" + said + " R ...`")
    if row.slot == "R?":
        # settle-stopped / settlement-status: exactly one of R (the Run whose
        # stopped attempt is settled) or --document (the retained request).
        given = bool(rest) and not rest[0].startswith("-")
        document = any(word == "--document" or word.startswith("--document=") for word in rest)
        if given == document:
            _refuse("`" + said + "` takes exactly one of R (the Run) or --document (the retained settlement request), "
                    + ("not both" if given else "and was given neither") + ": use `" + said + " R --instance <instance.json> ...` or `"
                    + said + " --instance <instance.json> --document <request.json>`")
    if row.slot is None or (row.slot == "R?" and (not rest or rest[0].startswith("-"))):
        return cli_renames.resolve(row)(words + rest, **named)
    if not rest or rest[0].startswith("-"):
        _refuse("`" + said + "` needs the Run first: `" + said + " R ...` (the Run's full UUID). List Jobs with their Runs "
                "with `" + cli_renames.spelled(["status", "--instance", "<instance.json>"]) + "`")
    item, rest = rest[0], rest[1:]
    # fresh-attempt's --instance is a state root and its prior Run's Work may
    # not exist yet (admission creates it): R is checked in the Run store its
    # own --store/--authority-uuid name; the Authority rule is admission's.
    probe = rest if row.flag == "--job" else [word for flag in ("--store", "--authority-uuid")
                                               for word in ([flag, cli_renames._take(rest, flag)[0]]
                                                            if cli_renames._take(rest, flag)[0] else [])]
    with _run_stores(probe) as (authority, jobs, selector), _selector_refusals():
        def current(pin):
            return current_run(pin, selector) if selector is not None else pin.selected_run
        item_selector.run(item, authority=authority, jobs=jobs, current=current)
    return cli_renames.resolve(row)(words + rest + [row.flag, item], **named)


def runs_of(pin, selector, *, clock=None):
    """Every Run of the pinned Job: `stage` (scheduled Runs, from their stages),
    `host` (045 host Runs opened for it) and `open_host` (those not closed)."""
    from baton_v12.job_manager import JobStore, host_phases
    from baton_v12.records import read_rows
    from tools.job_manager import _utc_clock
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-run-reader", clock=clock or _utc_clock()) as jobs:
        stage = sorted({row[0] for row in read_rows(jobs._connection, "stages", columns=("job_id",),
                                                    equal=(("work_id", pin.work_id),))})
        host = sorted(run for run in host_phases.host_run_ids(jobs)
                      if (host_phases.host_run_of(jobs, run) or {}).get("work_id") == pin.work_id)
        closed = host_phases._all(jobs, host_phases.CLOSE)
        open_host = [run for run in host if not closed.get(run)]
    return dict(stage=stage, host=host, open_host=open_host)


def _run_choices(pin, verb, runs):
    job = pin.display_id or pin.work_id
    return "; act on one by naming it: " + " or ".join(
        "`" + cli_renames.spelled([*verb, job, "--run", run, "--instance", "<instance.json>"]) + " ...`" for run in runs)


def current_run(pin, selector, *, clock=None, verb=("job", "cancel"), explicit=None, authority=None):
    """The Run a Job action acts on, by the same rule the status list shows as
    current (job_archive.current_runs): an open host Run of the Job, else the
    Authority's pinned selection, else the Job's one scheduled Run. `--run R`
    names one Run of this Job explicitly. More than one candidate is never
    chosen between: that refuses, naming each choice."""
    if selector is None:
        return explicit or pin.selected_run
    runs = runs_of(pin, selector, clock=clock)
    job = pin.display_id or pin.work_id
    if explicit is not None:
        from baton_v12.job_manager import JobStore
        from tools.job_manager import _utc_clock
        if explicit not in runs["host"]:
            with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                        incarnation="job-run-reader", clock=clock or _utc_clock()) as jobs:
                item_selector.run(explicit, authority=authority, jobs=jobs)
        if explicit not in runs["stage"] + runs["host"]:
            _refuse("Run " + explicit + " is not a Run of Job " + job + "; nothing was done. Its Runs are "
                    + (", ".join(runs["stage"] + runs["host"]) or "none") + " (see `"
                    + cli_renames.spelled(["job", "status", job, "--instance", "<instance.json>"]) + "`)")
        return explicit
    if len(runs["open_host"]) > 1:
        _refuse("Job " + job + " has " + str(len(runs["open_host"])) + " open host Runs (" + ", ".join(runs["open_host"])
                + "), so no single current Run is chosen; nothing was done" + _run_choices(pin, verb, runs["open_host"]))
    if runs["open_host"]:
        return runs["open_host"][0]
    if pin.selected_run is not None:
        return pin.selected_run
    if len(runs["stage"]) > 1:
        _refuse("Job " + job + " has " + str(len(runs["stage"])) + " Runs (" + ", ".join(runs["stage"])
                + ") and no recorded Run selection, so no Run is chosen for it; nothing was done"
                + _run_choices(pin, verb, runs["stage"]))
    return runs["stage"][0] if runs["stage"] else None


def host_close_step(job, place):
    """057: the ONE owner command that closes a host-fixed Job: it finishes any
    open host phase (superseded), ends its host Run and closes the Job."""
    return cli_renames.spelled(["job", "close", job, "--instance", place, "--participant", "<owner-participant>",
                                "--request-id", "<new-uuid>", "--outcome", "satisfying", "--evidence", "<commit>",
                                "--rationale", "<text>"])


def _host_run_refusal(pin, hosts, verb, selector, *, others=(), authority=None):
    """A Run verb on 045 host Runs: they have no stages to cancel, mark or integrate.
    07D: the refusal carries its exits as data; the first ends every open host Run and keeps the Job."""
    from baton_v12.worker_manager.integration_retirement import _exit
    job = pin.display_id or pin.work_id
    said = (("Run " + hosts[0] + " is Job " + job + "'s host Run" if len(hosts) == 1 else
             "Runs " + ", ".join(hosts) + " are Job " + job + "'s open host Runs") + " (MANUAL, no scheduled stages), so `"
            + cli_renames.spelled(list(verb)) + "` has nothing to act on; nothing was done. ")
    work = authority.project_work(pin.work_id) if authority is not None else {}
    instance = ["--instance", selector["path"]]
    if work.get("status") == "closed":
        # 057: the Job is already closed; archiving it ends the host Run. Never
        # point at a close that would refuse "already closed".
        from baton_v12.job_manager.job_archive import step
        refusal = command_errors.CommandRefusal(
            said + "Job " + job + " is already closed (" + str(work.get("outcome")) + "); archive it with "
            + step("archive", job=job, instance=selector["path"]) + ", which ends its open host Run")
        raise exits.attach(refusal, [_exit("Archive", command_errors.installed_argv(["job", "archive", job, *instance]),
                                           "archive the closed Job, which ends its open host Run")])
    end = ["job", "end-host-run", job, *instance]
    close = ["job", "close", job, *instance, "--participant", "OWNER", "--request-id", "NEW-UUID",
             "--outcome", "satisfying", "--evidence", "COMMIT", "--rationale", "TEXT"]
    refusal = command_errors.CommandRefusal(
        said + "To stop work on it and keep the Job open (it shows PARKED again; reopen later with `"
        + cli_renames.spelled(["job", "open-host-run", job]) + "`), end the host Run: `" + cli_renames.spelled(end)
        + "`. Close the Job in one command instead, which finishes any open host phase (superseded), ends this host Run and "
        "closes the Job: `" + host_close_step(job, selector["path"]) + "` (a fix delivered on main), or with another `--outcome`"
        + (_run_choices(pin, verb, others) if others else ""))
    raise exits.attach(refusal, [_exit("End", command_errors.installed_argv(end),
                                       "end every open host Run of the Job and keep the Job open (reopen later with job open-host-run)"),
                                 _exit("Close", command_errors.installed_argv(close), "or close the Job with the commit that delivered it",
                                       ["OWNER", "NEW-UUID", "COMMIT", "TEXT"])])


def run_main(argv):
    """`run close R`: close a Run that belongs to no Job (a MANUAL research
    container), with the old close-job's operands and semantics: optional
    comment and operation (the owning API refuses ordinary closure operands on
    a container), the 045 open-phase refusal, and exact replay. A Run that has
    a Job closes through `job close J`, so this refuses it, naming that."""
    parser = command_errors.ArgumentParser(prog=cli_renames.spelled(["run"]),
                                           description="Act on one Run (R) that belongs to no Job.")
    verbs = parser.add_subparsers(dest="verb", metavar="{close}", required=True)
    closing = verbs.add_parser("close", prog=cli_renames.spelled(["run", "close"]),
                               help="Close a MANUAL Run that belongs to no Job (a research container).",
                               description=run_main.__doc__.split("\n\n")[0])
    item = closing.add_argument("R", help="the Run: its full UUID")
    closing.add_argument("--instance", required=True, help="installed instance.json selector")
    closing.add_argument("--comment", help="exact nonblank owner comment, where the Run's closure takes one")
    command_errors.request_id(closing, dest="operation")
    _item_first(closing, item)
    args = parser.parse_args(argv)
    owner = cli_renames._job_of_run(["--instance", args.instance], args.R)
    if owner:
        _refuse("Run " + args.R + " belongs to Job " + owner + ", which closes as a whole with `" + cli_renames.spelled(
            ["job", "close", owner, "--instance", args.instance, "--participant", "<owner-participant>", "--request-id",
             "<new-uuid>", "--outcome", "<outcome>", "--rationale", "<text>"]) + "`; nothing was done")
    from tools import manual_job
    argv = ["close-job", "--instance", args.instance, "--job", args.R]
    for flag, value in (("--comment", args.comment), ("--request-id", args.operation)):
        if value is not None:
            argv += [flag, value]
    return manual_job.main(argv)


# -- help -------------------------------------------------------------------

class _Captured(Exception):
    pass


def _captured(call):
    """The first parser `call` parses with; a help epilog built from another
    parser (cli_help.form) is not consulted while capturing."""
    captured = []

    def capture(parser, *args, **kw):
        captured.append(parser)
        raise _Captured

    # Plain attribute swaps, not unittest.mock: the packaged runtime does not
    # bundle unittest.mock, and this runs for every `--help`.
    from tools import cli_help
    parse, form = argparse.ArgumentParser.parse_known_args, cli_help.form
    argparse.ArgumentParser.parse_known_args, cli_help.form = capture, (lambda *args, **kw: "")
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                call()
            except _Captured:
                pass
    finally:
        argparse.ArgumentParser.parse_known_args, cli_help.form = parse, form
    return captured[0] if captured else None


def _remove(parser, action):
    parser._remove_action(action)
    for group in parser._action_groups:
        if action in group._group_actions:
            group._group_actions.remove(action)
    for option in action.option_strings:
        parser._option_string_actions.pop(option, None)


def _item_first(parser, item):
    """Print J or R first in the usage line, exactly where the router takes it
    (directly after the verb): argparse puts positionals last, and a usage line
    copied as written must run."""
    import re
    parser._actions.remove(item)
    try:
        rest = " ".join(parser.format_usage().split())[len("usage: " + parser.prog):].strip()
    finally:
        parser._actions.append(item)
    word = item.metavar or item.dest
    # One unit per usage element, never split: `[--flag VALUE]`, `--flag VALUE`, `(a | b)`.
    units = re.findall(r"\[[^\]]*\]|\([^)]*\)|--?[^\s\[(]+(?: (?![-\[(])[^\s\[(]+)?|\S+", rest)
    indent = " " * (len("usage: " + parser.prog) + 1)
    lines = ["usage: " + parser.prog + " " + ("[" + word + "]" if item.nargs == "?" else word)]
    for unit in units:
        if len(lines[-1]) + 1 + len(unit) > 79 and lines[-1].strip():
            lines.append(indent + unit)
        else:
            lines[-1] += " " + unit
    parser.usage = "\n".join(lines)[len("usage: "):]
    return parser


def owning_parser(row, operands=None):
    """The parser that serves this new leaf, as its help shows it: the owning
    parser's operands, minus the item flag and supplied operands, plus J.
    `operands` (the words after the verb) selects `job create`'s form: without
    --schedule it is the parked form (015)."""
    # A refusal-only row (an old spelling) shows its dispatched row's help.
    row = next((one for one in cli_renames.RENAMES if one.new == row.new and one.purpose is not None), row)
    if row.new == ("job", "create") and operands is not None and "--schedule" not in operands:
        from tools import job_capture_command
        return job_capture_command._parser(cli_renames.spelled(row.new), revise=False)
    if row.slot == "pin":
        if row.handler.startswith("tools.job_finish:"):
            from tools import job_finish
            parser = job_finish.parser_for(row.new[1])
        elif row.handler.startswith("tools.job_rounds:"):
            # 09E: `job rounds` is served by its own parser, never `job close`'s.
            from tools import job_rounds
            parser = job_rounds.parser()
        else:
            parser = command_errors.ArgumentParser(prog=cli_renames.spelled(row.new), description=close.__doc__.split("\n\n")[0])
            _close_options(parser)
        return _item_first(parser, parser.add_argument("J", help="the Job: display ID such as 0AB, or full <8 hex>-W<n>"))
    words, named = _named(row)
    if row.new == ("run", "start-phase"):
        # Two forms, selected by --request-id: the ordinary owner Start here,
        # the research-container form beside it (`_help`).
        from tools import owner_phase_start
        return _adapted(_captured(lambda: owner_phase_start.main(["--help"])), row, ())
    parser = _captured(lambda: cli_renames.resolve(row)(words + ["--help"], **named))
    return _adapted(parser, row, _HELP_PATH.get(row.new, words))


def _adapted(parser, row, path):
    """The owning parser as the new leaf shows it: its operands, minus the item
    flag and supplied operands, plus the item (J or R)."""
    if parser is None:
        return None
    for word in path:
        for action in list(parser._actions):
            if isinstance(action, argparse._SubParsersAction) and word in action.choices:
                parser = action.choices[word]
                break
            if not action.option_strings and action.choices is not None and word in action.choices:
                _remove(parser, action)
                break
    hidden = set(_SUPPLIED.get(row.new, ())) | ({row.flag} if row.flag else set()) | ({"--work", "--job"} if row.slot else set())
    for action in list(parser._actions):
        if set(action.option_strings) & hidden:
            _remove(parser, action)
    parser.prog = cli_renames.spelled(row.new)
    item = None
    if row.slot in ("R", "R?"):
        item = parser.add_argument("R", nargs="?" if row.slot == "R?" else None,
                            help="the Run: its full UUID" + ("; or name the attempt by --document" if row.slot == "R?" else ""))
    elif row.slot:
        item = parser.add_argument("J", nargs="?" if row.slot == "work?" else None,
                            help="the Job: display ID such as 0AB, or full <8 hex>-W<n>"
                                 + ("; the action pins the Job's current Run" if row.slot == "run" else ""))
    if row.slot == "run":
        parser.add_argument("--run", metavar="R", help="act on this Run of the Job instead of its current Run "
                                                       "(required when the Job has more than one candidate Run)")
    if row.new == ("job", "create"):
        parser.add_argument("--schedule", action="store_true", required=True,
                            help="create the Job and schedule its first Run (omit it for a parked Job; see above)")
    return parser if item is None else _item_first(parser, item)


def manual_create_parser():
    """`job create --schedule --mode manual`: the MANUAL Run form."""
    from tools import manual_job
    parser = _captured(lambda: manual_job.main(["create", "--help"]))
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            parser = action.choices["create"]
            break
    parser.prog = cli_renames.spelled(["job", "create", "--schedule"])
    parser.description = "MANUAL Run creation (selected by --mode manual)."
    return parser


def _help(row):
    parser = owning_parser(row)
    if parser is None:
        _refuse("no help for " + cli_renames.spelled(row.new))
    if row.new == ("run", "start-phase"):
        from tools import manual_job
        print("Ordinary owner Start (selected by --request-id):")
        parser.print_help(sys.stdout)
        print("\nResearch-container Start (without --request-id):")
        _adapted(_captured(lambda: manual_job.main(["start-phase", "--help"])), row, ("start-phase",)).print_help(sys.stdout)
        return 0
    if row.new == ("job", "create"):
        # 015: three forms. Without --schedule, a parked Job with no Run.
        from tools import job_capture_command
        print("Parked Job (no --schedule; no Run until " + _schedule_line("<job>", "<instance.json>") + "):")
        job_capture_command._parser(cli_renames.spelled(row.new), revise=False).print_help(sys.stdout)
        print("\nCreate and schedule its first Run (--schedule):")
    parser.print_help(sys.stdout)
    if row.new == ("job", "create"):
        print()
        manual_create_parser().print_help(sys.stdout)
    return 0


# -- job close ----------------------------------------------------------------

def _evidence_kinds():
    from baton_v12.authority.satisfied_elsewhere import KINDS
    return KINDS


def _close_options(parser):
    parser.add_argument("--instance", required=True, help="installed instance.json selector")
    parser.add_argument("--participant", required=True, help="the owner participant closing the Job")
    command_errors.request_id(parser, dest="operation_id", required=True)
    parser.add_argument("--outcome", required=True, help="the Job's closing outcome, recorded as given (never converted to DONE)")
    parser.add_argument("--rationale", required=True, help="the owner's reason; also the Run closure comment")
    parser.add_argument("--proposal", default=None)
    parser.add_argument("--expect-candidate-digest", default=None)
    parser.add_argument("--root", default=None)
    parser.add_argument("--expect-assignment", default=None,
                        help="a JSON document holding the exact assignment identity this close ends, when one is live")
    parser.add_argument("--evidence", default=None, metavar="REF",
                        help="delivery evidence (default kind: a full main commit hash): closes a host-fixed Job, or a "
                             "satisfied-elsewhere one, with no Baton candidate; --outcome satisfying --evidence on a host Job "
                             "is recorded as satisfied-elsewhere (no Baton candidate)")
    parser.add_argument("--integration-run", default=None, metavar="R",
                        help="093: close satisfying on Run R's recorded integration (job record-integration), its receipt "
                             "the acceptance; what job finish does for an integrated Job")
    parser.add_argument("--evidence-kind", default="main-commit", choices=_evidence_kinds(),
                        help="the kind of --evidence (as `job satisfied-elsewhere`); work takes a Job ID, display (04J) or full")


def run_states(pin, selector, *, clock, runs=None):
    """07H: `admission_drain.run_states` of the Job's scheduled Runs, `{Run: (live, terminal, disposition)}`,
    read with the manager observation (the instance's control store, read-only)."""
    from baton_v12.job_manager import JobStore, admission_drain
    from baton_v12.worker_manager import ControlStore
    runs = runs or runs_of(pin, selector, clock=clock)
    if not runs["stage"]:
        return {}
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="job-run-reader", clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="job-run-reader", clock=clock) as control:
        return admission_drain.run_states(jobs, runs["stage"], admission_drain.observer(control))


def unfinished_runs(pin, selector, *, clock, runs=None):
    """07H: `[(run, live)]` for each scheduled Run of the Job that is not terminal (`run_states`).
    MANUAL host Runs are not listed: the closing or archiving act ends them (057)."""
    return [(run_, live) for run_, (live, terminal, _how) in run_states(pin, selector, clock=clock, runs=runs).items() if not terminal]


def _selector_of(rest):
    """07H: the instance an `--authority-store` path belongs to (`instance.layout`: its stores sit under the
    destination), or None when that instance has no Run store."""
    import os
    from tools import instance
    store, _ = cli_renames._take(rest, "--authority-store")
    if not store:
        return None
    # 07H: the real path, so a directory alias of the same store never skips the gate.
    real = os.path.realpath(store)
    places = instance.layout(os.path.dirname(os.path.dirname(real)))
    if real != os.path.realpath(places["authority_store"]) or not os.path.isfile(places["job_store"]):
        return None
    return dict(job_store=places["job_store"], control_store=places["control_store"], path=places["instance"],
                authority_uuid=cli_renames._take(rest, "--authority-uuid")[0])


def _require_terminal_runs(pin, selector, act):
    if selector is None:
        return
    from tools.job_manager import _utc_clock
    unfinished = unfinished_runs(pin, selector, clock=_utc_clock())
    if unfinished:
        refuse_unfinished(pin, selector["path"], unfinished, act)


def unfinished_exits(pin, place, unfinished):
    """07H: per non-terminal Run its exit as argv: `job cancel J --run R` for a live Run,
    `job complete-run J --run R --message <text>` for any other."""
    from baton_v12.worker_manager.integration_retirement import _exit
    job = pin.display_id or pin.work_id
    return [_exit("Cancel", command_errors.installed_argv(["job", "cancel", job, "--run", run_, "--instance", place, "--reason", "<text>"]),
                  "stop live Run " + run_ + "; once its shutdown completes it is terminal (CANCELLED)", ["<text>"]) if live else
            _exit("Complete", command_errors.installed_argv(["job", "complete-run", job, "--run", run_, "--instance", place,
                                                             "--message", "<text>"]),
                  "mark Run " + run_ + " COMPLETED with your message (a commit or anything else)", ["<text>"])
            for run_, live in unfinished]


def require_cleaned(place, runs, *, clock=None):
    """I141: THE ONE GUARD (`cancellation.require_cleaned`) for each of `runs` of the instance at `place`:
    a cancelled Run whose cancellation cleanup is outstanding refuses with that reason and its
    `run settle-attempt` exits, before any command's own refusal, receipt or effect."""
    if not runs:
        return
    from baton_v12.job_manager import JobStore, cancellation
    from baton_v12.worker_manager import ControlStore
    from tools import instance
    from tools.job_manager import _utc_clock
    selector = instance.read(place)
    clock = clock or _utc_clock()
    with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                incarnation="cleanup-guard", clock=clock) as jobs, \
            ControlStore.open_readonly(selector["control_store"], incarnation="cleanup-guard", clock=clock) as control:
        for run in runs:
            cancellation.require_cleaned(jobs, run, control)


def refuse_unfinished(pin, place, unfinished, act):
    """07H: refuse `act` (close, finish, archive, ...) while any Run is not terminal, naming each Run's exit.
    I141: a cancelled Run whose cleanup is outstanding refuses with that reason first (`require_cleaned`)."""
    require_cleaned(place, [run_ for run_, _live in unfinished])
    job = pin.display_id or pin.work_id
    ways = unfinished_exits(pin, place, unfinished)
    refusal = command_errors.CommandRefusal(
        "Job " + job + " cannot be " + act + " while a Run is not terminal: "
        + "; ".join("Run " + run_ + (" is live" if live else " is not live and has no final disposition") for run_, live in unfinished)
        + ". Every Run must be terminal first: " + "; ".join("`" + shlex.join(one["command"]) + "`" for one in ways)
        + "; then rerun; nothing was done")
    raise exits.attach(refusal, ways)


def _close_grant_refusal(job, args, authority, scope, place, retry=None, tail="nothing was closed"):
    """08X: a participant without `close` in the Job's scope: `bootstrap.owner_refusal`, whose retry is this same
    close as the instance owner (same request id: nothing was bound), or the caller's `retry` (`job finish`'s: the
    same finish as the owner) with its `tail`."""
    from tools import bootstrap

    def own(owner):
        words = ["job", "close", job, "--instance", place, "--participant", owner, "--request-id", args.operation_id,
                 "--outcome", args.outcome, "--rationale", args.rationale]
        for name in ("proposal", "expect_candidate_digest", "root", "expect_assignment", "evidence", "integration_run"):
            if getattr(args, name) is not None:
                words += ["--" + name.replace("_", "-"), getattr(args, name)]
        return words + (["--evidence-kind", args.evidence_kind] if args.evidence is not None else [])
    raise bootstrap.owner_refusal(authority, args.participant, "close", scope, place,
                                  "participant " + repr(args.participant) + " does not hold the close capability in Job "
                                  + job + "'s scope", retry=retry or own, tail=tail)


def _job_closure_refusal(pin, args, authority, runs=None, refused=None, selector=None):
    """The Job closure's own operand checks, made before any Run is closed, so
    a request the Job closure would refuse never leaves an ended Run under an
    open Job. The Job closure re-checks all of them when it runs."""
    from baton_v12.authority.core import INTAKE_OUTCOMES
    from tools import disposition_command
    job = pin.display_id or pin.work_id
    runs = runs or dict(stage=[], host=[])
    place = args.instance
    if args.integration_run is not None:
        # 093: a Run's recorded integration is the whole acceptance of a satisfying closure.
        fault = disposition_command.integration_run_fault(args.outcome, ["--" + name.replace("_", "-") for name in (
            "proposal", "expect_candidate_digest", "root", "evidence") if getattr(args, name) is not None])
        if fault is not None:
            return fault
        if args.integration_run not in runs["stage"]:
            return "Run " + args.integration_run + " is not a scheduled Run of Job " + job
        if selector is not None:
            # Review r2 EDGE: the receipt is checked before any host Run is ended (`disposition close` re-checks it).
            from baton_v12.job_manager import JobStore
            from tools.job_manager import _utc_clock
            with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                        incarnation="job-close-reader", clock=_utc_clock()) as jobs:
                if disposition_command.run_acceptance(jobs, pin.work_id, args.integration_run)[0] is None:
                    return ("Run " + args.integration_run + " of Job " + job + " has no recorded integration "
                            "(`job record-integration`)")
    elif args.evidence is not None:
        # 057: delivery evidence reuses the satisfied-elsewhere model (typed
        # owner citation, no review or integration receipt).
        named = ["--" + name.replace("_", "-") for name in ("proposal", "expect_candidate_digest", "root") if getattr(args, name) is not None]
        if named:
            return "--evidence cites delivery outside Baton and does not take " + ", ".join(named)
        if args.outcome == disposition_command.SATISFYING and runs["stage"]:
            return ("Job " + job + " has scheduled Runs (" + ", ".join(runs["stage"]) + "), so a satisfying closure accepts its reviewed "
                    "candidate with --proposal, --expect-candidate-digest and --root; a fix delivered outside Baton closes with "
                    "--outcome satisfied-elsewhere --evidence <commit>")
        if args.outcome not in (disposition_command.SATISFYING, "satisfied-elsewhere"):
            return ("--evidence cites delivery, so it closes with --outcome satisfying (a host-fixed Job) or satisfied-elsewhere, "
                    "not " + repr(args.outcome))
        from baton_v12.authority import Refusal
        from baton_v12.authority.satisfied_elsewhere import attributed, compose
        try:
            compose(args.rationale if args.rationale.strip() else "-", args.evidence_kind, args.evidence, pin.work_id)
            # 08X (review r3): the Authority's attribution rule, before any host Run is ended.
            attributed(args.evidence_kind, args.evidence, args.participant)
        except Refusal as refusal:
            from baton_v12 import command_line
            return str(refusal) + " (" + command_line.operand("--evidence-kind", args.evidence_kind) + ")"
    elif args.outcome == "satisfied-elsewhere":
        return ("a satisfied-elsewhere ending needs typed delivering evidence: add --evidence <commit> (and --evidence-kind), or use `"
                + cli_renames.spelled(["job", "satisfied-elsewhere", job, "--help"]) + "`")
    elif args.outcome == disposition_command.SATISFYING and runs["host"] and not runs["stage"]:
        if not all(getattr(args, name) is None for name in ("proposal", "expect_candidate_digest", "root")):
            return "Job " + job + "'s only Runs are MANUAL host Runs, which have no Baton candidate; close it with --evidence <commit> instead"
        return ("Job " + job + "'s only Runs are MANUAL host Runs, which have no Baton candidate to accept; close it in one command "
                "with its delivering commit: `" + host_close_step(job, place) + "`")
    if args.outcome not in INTAKE_OUTCOMES:
        return (repr(args.outcome) + " is not a Job closing outcome; use --outcome one of "
                + ", ".join(sorted(set(INTAKE_OUTCOMES) - {"satisfied-elsewhere"})))
    if not args.rationale.strip():
        return "--rationale must say why the Job closes (it is also every Run closure's comment)"
    if disposition_command.ACCEPTANCE_MARKER in args.rationale:
        return "a rationale may not contain " + repr(disposition_command.ACCEPTANCE_MARKER) + "; the Job closure composes that line"
    named = [name for name in ("proposal", "expect_candidate_digest", "root") if getattr(args, name) is not None]
    if args.evidence is None and args.integration_run is None and args.outcome == disposition_command.SATISFYING and len(named) != 3:
        return "a satisfying closure names the candidate it accepts: --proposal, --expect-candidate-digest and --root are required"
    if args.outcome != disposition_command.SATISFYING and named:
        return ("a " + repr(args.outcome) + " closure does not take " + ", ".join("--" + one.replace("_", "-") for one in named))
    scope = authority.project_work(pin.work_id)["scope"]
    if not args.participant.strip() or not authority.holds_capability(args.participant, "close", scope=scope):
        _close_grant_refusal(job, args, authority, scope, place, **(refused or {}))
    return None


def close(pin, rest, *, authority, selector, clock=None, refused=None):
    """Close a Job, composing the closure of each of its Runs that needs one.

    The Job closure's operands are checked first; a request it would refuse
    closes nothing. 07H: every scheduled Run must already be terminal
    (`admission_drain.run_states`); otherwise the close refuses naming `job
    cancel J --run R` for a live Run and `job complete-run J --run R` for any
    other, and closes nothing. 08X: `refused` (`retry`, `tail`) is what a caller acting through this close (`job
    finish`) offers when the participant lacks `close`. A host Run has no worker to stop, so this close
    ends it (057, owner ruling 2026-12-16): an open host phase finishes
    `superseded` with the Job's outcome as its evidence. The outcome is
    recorded exactly as given, except that --evidence (a host-fixed Job's
    commit) records the satisfied-elsewhere citation; no closure here turns a
    cancellation or a satisfied-elsewhere into DONE.
    """
    from tools.job_manager import _utc_clock
    clock = clock or _utc_clock()
    if selector is None:
        _refuse("`job close` needs --instance <instance.json>: it composes the Run closure from that instance")
    parser = command_errors.ArgumentParser(prog=cli_renames.spelled(["job", "close"]) + " J")
    _close_options(parser)
    # 06H: a display-ID `work` citation becomes its canonical Job ID in the argv, before anything else reads it.
    rest = cited_job(authority, pin, ["job", "close", pin.display_id or pin.work_id, *rest], "--evidence", selector=selector)[3:]
    args = parser.parse_args(rest)
    job = pin.display_id or pin.work_id
    runs = runs_of(pin, selector, clock=clock)
    said = _job_closure_refusal(pin, args, authority, runs, refused, selector=selector)
    if said is not None:
        _refuse(said + "; nothing was closed")
    # 057: --evidence records the satisfied-elsewhere citation (a host fix has no Baton candidate).
    recorded = "satisfied-elsewhere" if args.evidence is not None else args.outcome
    # 07H: every scheduled Run must already be terminal; a Run the owner holds is never closed implicitly.
    unfinished = unfinished_runs(pin, selector, clock=clock, runs=runs)
    if unfinished:
        refuse_unfinished(pin, args.instance, unfinished, "closed")
    from baton_v12.job_manager import JobStore, host_phases
    from tools.manual_job import _owner_actor
    answer = dict(job=job, work_id=pin.work_id, runs=[dict(run=run_, run_state="ended", run_closure=None) for run_ in runs["stage"]],
                  job_closure=None)
    for run_ in runs["host"]:
        # 057 (owner ruling 2026-12-16), the one exception to 07H: a MANUAL host
        # Run has no worker to stop, so closing its Job ends it: any open host
        # phase finishes superseded with the Job's outcome as evidence, then the
        # Run closes with the rationale as its comment. Attributed to the owner;
        # a retry reports this close's own host closure.
        with JobStore.open_readonly(selector["job_store"], authority_uuid=selector["authority_uuid"],
                                    incarnation="job-close-reader", clock=clock) as jobs:
            hosted = (host_phases._all(jobs, host_phases.CLOSE).get(run_) or [None])[0]
        entry = dict(run=run_, run_state="ended" if hosted else "held", run_closure=None)
        answer["runs"].append(entry)
        if hosted is not None:
            if hosted.get("comment") == args.rationale:
                entry.update(run_state="held", run_closure=json.loads(json.dumps(hosted)))
            continue
        evidence = ["Job " + job + " close: " + recorded] + ([args.evidence_kind + " " + args.evidence] if args.evidence else [])
        item_selector.recheck(authority, pin)
        with JobStore.open(selector["job_store"], authority_uuid=selector["authority_uuid"], incarnation="job-close",
                           clock=clock) as jobs:
            entry["run_closure"] = host_phases.end_with_job(jobs, authority, run_, reason=args.rationale, evidence=evidence,
                                                            actor=_owner_actor(selector, selector["path"]))
    from tools import disposition_command
    argv = ["close", "--authority-store", selector["authority_store"], "--authority-uuid", selector["authority_uuid"],
            "--participant", args.participant, "--work", pin.work_id, "--request-id", args.operation_id,
            "--outcome", args.outcome, "--rationale", args.rationale]
    if args.evidence is not None:
        argv = ["satisfied-elsewhere", *argv[1:argv.index("--outcome")], "--rationale", args.rationale,
                "--evidence-kind", args.evidence_kind, "--evidence-reference", args.evidence]
        answer["requested_outcome"], answer["recorded_outcome"] = args.outcome, recorded
        if args.outcome != recorded:
            answer["note"] = "recorded as satisfied-elsewhere (no Baton candidate)"
    for name in ("proposal", "expect_candidate_digest", "root", "expect_assignment"):
        if getattr(args, name) is not None:
            argv += ["--" + name.replace("_", "-"), getattr(args, name)]
    if args.integration_run is not None:
        argv += ["--integration-run", args.integration_run, "--job-store", selector["job_store"]]
    item_selector.recheck(authority, pin)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = disposition_command.main(argv)
    if code != 0:
        if any(one["run_closure"] for one in answer["runs"]):
            print(json.dumps(answer, sort_keys=True))
            command_errors.diagnostic("the Run closures above are recorded; fix the Job closure refusal and rerun the same "
                                      "`job close` (every step replays)", file=sys.stderr)
        return code
    answer["job_closure"] = json.loads(out.getvalue())
    print(json.dumps(answer, sort_keys=True))
    return 0
