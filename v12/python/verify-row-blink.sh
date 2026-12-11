#!/bin/sh
# 00P row-change cue: the ported v11 W33/W105 blink over deterministic clocks
# and fed status documents. Pure screen functions and Session adoption; no
# terminal, store, engine, provider, network or live instance.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec python3 -B - <<'CHECK'
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from tools import parallel_test

names = ["tests.tools.test_row_blink"]
loaded = unittest.TestLoader().loadTestsFromNames(names)
ids = [test.id() for test in parallel_test.iterate(loaded)]
# The acceptance behaviors must stay collected: a silent drop here would
# un-account the transition, baseline, expiry and composition regressions.
required = ["tests.tools.test_row_blink.TrueTransitions." + case for case in (
    "test_the_first_sighting_is_a_cold_baseline_and_arms_nothing",
    "test_a_true_transition_blinks_the_whole_visible_row_and_rearms",
    "test_the_cue_expires_by_elapsed_time_without_input_or_another_read")] + [
    "tests.tools.test_row_blink.NothingElseTriggers." + case for case in (
    "test_unchanged_statuses_repaints_keys_and_timers_never_arm_or_extend",
    "test_filter_changes_never_trigger_and_only_visible_rows_carry_the_cue",
    "test_the_detail_screen_shows_no_index_cue")] + [
    "tests.tools.test_row_blink.Reconnect"
    ".test_a_reconnect_establishes_a_cold_baseline_and_later_changes_still_arm",
    "tests.tools.test_row_blink.Reconnect"
    ".test_a_reconnect_within_the_deadline_carries_no_stale_cue",
    "tests.tools.test_row_blink.Composition"
    ".test_selection_and_cue_compose_instead_of_replacing_each_other",
    "tests.tools.test_row_blink.Composition"
    ".test_a_selected_changed_row_blinks_and_stays_selected_end_to_end"]
missing = sorted(set(required) - set(ids))
if missing:
    print("[row-blink] missing required cases:", ", ".join(missing), file=sys.stderr)
    raise SystemExit(1)
print("[row-blink] Python", sys.version.split()[0],
      "jsonschema", importlib.metadata.version("jsonschema"), flush=True)
started = time.monotonic()
with tempfile.TemporaryDirectory(prefix="row-blink-check-",
                                 dir=os.environ.get("TMPDIR") or ("/scratch" if Path("/scratch").is_dir() else None)) as directory:
    plan, report = Path(directory, "plan.json"), Path(directory, "report.json")
    plan.write_text(json.dumps(dict(ids=ids, report=str(report))))
    status = parallel_test.run_shard(plan)
    result = json.loads(report.read_text())
result["label"] = "row-blink"
ledger = parallel_test.account(ids, [result])
ledger["seconds"] = time.monotonic() - started
ledger["interpreter"] = sys.executable
ledger["groups"] = ["tools-pure"]
for failure in result["failures"] + result["errors"]:
    print(failure["id"], failure["trace"], file=sys.stderr)
parallel_test.present_accounting(ledger, sys.stdout)
print("[row-blink] elapsed", round(ledger["seconds"], 3), "seconds")
if os.environ.get("BATON_ROW_BLINK_SUMMARY"):
    Path(os.environ["BATON_ROW_BLINK_SUMMARY"]).write_text(json.dumps(ledger, indent=2) + "\n")
raise SystemExit(0 if status == 0 and ledger["ok"] else 1)
CHECK
