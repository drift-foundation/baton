"""094 (owner 2026-12-22): `job rounds J [--run R] [--json]` -- the implementer/reviewer exchange of one
Job's Run in plain words, read-only.

The same story the TUI Details show: every phase's head line, then every round in order -- each attempt's
time, cost and outcome, the implementer's report and the review's verdict and findings, whole. The phase
words are the status read's (`job_status.read`, scoped to the Run); what each attempt handed in is the
recorded exchange (`job_status.read_rounds`); `job_observation.run_rounds` composes them and
`job_observation.rounds_lines` renders them, exactly as for the TUI. Nothing is written or acknowledged.
"""
import json
import sys

from tools import cli_renames, command_errors, instance, job_command, job_observation, job_status

DESCRIPTION = ("Print the implementer/reviewer exchange of the Job's current Run (or --run R): every phase's state, "
               "round, time and worker, then every round in order with the implementer's report and the review's "
               "verdict and findings in full. Read-only.")


def parser():
    held = command_errors.ArgumentParser(prog=cli_renames.spelled(["job", "rounds"]), description=DESCRIPTION)
    held.add_argument("--instance", default=None, help="instance.json selector (default: this command's own instance)")
    held.add_argument("--run", default=None, metavar="R", help="the Run to read (default: the Job's current Run)")
    held.add_argument("--json", action="store_true", help="print the rounds as one JSON document (schema "
                      + job_observation.ROUNDS_SCHEMA + ")")
    return held


def rounds_of(selector, run, work=None):
    """`job_observation.run_rounds` of one Run of an installed instance: its status read and its recorded
    exchange, under the Jobs display id WORK. A recorded exchange that cannot be read is said in the result,
    never a failure."""
    settings = instance.settings(selector)
    document = job_status.read(settings, job_ids=[run])
    job = next((one for one in document.get("jobs") or () if isinstance(one, dict) and one.get("job_id") == run),
               {"job_id": run, "stages": []})
    try:
        recorded, why = job_status.read_rounds(settings, run), None
    except Exception as failure:                     # noqa: BLE001 -- said in the rounds, never a failed read
        recorded, why = None, "the recorded rounds could not be read: " + type(failure).__name__ + ": " + str(failure)
    return job_observation.run_rounds(document, job, recorded, unavailable=why, work=work)


def text_lines(rounds):
    """The plain-text story: the Job and Run, every phase's head line, then `rounds_lines` indented by depth."""
    lines = ["Job " + str(rounds["job"]) + " · Run " + str(rounds["run"]), "Phases"]
    lines += ["  " + str(phase["label"]) + ": " + job_observation.phase_head(phase) for phase in rounds["phases"]] or ["  none"]
    return lines + ["  " * depth + text for depth, text in job_observation.rounds_lines(rounds)]


def main(pin, rest, *, authority, selector, stream=None):
    args = parser().parse_args(rest)
    stream = sys.stdout if stream is None else stream
    run = job_command.current_run(pin, selector, verb=("job", "rounds"), explicit=args.run, authority=authority)
    job = pin.display_id or pin.work_id
    if run is None:
        job_command._refuse("Job " + job + " has no Run yet, so it has no rounds; schedule its first Run with "
                            + job_command._schedule_line(job, selector["path"]))
    rounds = rounds_of(selector, run, job)
    if args.json:
        print(json.dumps(rounds, indent=2, sort_keys=True), file=stream)
    else:
        print("\n".join(job_observation.visible_line(line) for line in text_lines(rounds)), file=stream)
    return 0
