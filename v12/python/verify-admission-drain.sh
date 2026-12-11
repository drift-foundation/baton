#!/bin/sh
# Explicit stage: implementation delivery must change this default and run
# --implementation. Never infer design mode from a missing/broken import.
set -eu
DEFAULT_STAGE=implementation
mode=${1:-$DEFAULT_STAGE}
case "$mode" in
    design|--design) mode=design ;;
    implementation|--implementation) mode=implementation ;;
    *) echo 'usage: verify-admission-drain.sh [--design|--implementation]' >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || exit 2
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
if [ -z "${TMPDIR:-}" ] && [ -d /scratch ]; then export TMPDIR=/scratch; fi
exec python3 -B - "$mode" <<'CHECK'
import hashlib
import importlib
import json
import os
import pathlib
import platform
import sys
import time
import unittest

started = time.monotonic()
mode = sys.argv[1]
root = pathlib.Path.cwd()
design = root.parent / "docs" / "ADMISSION-DRAIN.md"
required = {
    "OwnerInterface": ["test_control_replay"],
    "RequestAcceptance": ["test_all_intake_surfaces", "test_continuation_boundary"],
    "ConcurrentSubmission": ["test_drain_race", "test_lost_reply"],
    "RestartRetention": ["test_pending_recovery", "test_resume_once"],
    "JobBetweenPhases": ["test_internal_work"],
    "WorkerClosure": ["test_bound_progress", "test_pool_omission"],
    "RetirementSafety": ["test_safety_and_owner_choice"],
    "InstanceSafety": ["test_stop_races", "test_switch_retention"],
    "ContextReuse": ["test_same_instance_resume"],
}
sections = [
    "The drain boundary", "Ordering for racing submissions and idempotent retries",
    "Restart retention", "Worker closure", "Retirement and the three safety answers",
    "Instance safe-to-stop and ready-to-switch", "Outstanding work and owner decisions report",
    "Deterministic acceptance matrix", "Gate script contract: verify-admission-drain.sh",
]
ledger = {"schema": "baton.admission-drain.verification/1", "mode": mode,
          "python": platform.python_version(), "artifact_checks": {},
          "collected": [], "executed": [], "passed": [], "failed": [],
          "errors": [], "skipped": [], "unaccounted": [], "duplicates": [],
          "failure": None, "implementation_verified": False}


def identity():
    paths = [design, root / "verify-admission-drain.sh"]
    # Bind all implementation/test bytes available in this portable checkout.
    for directory in (root / "src", root / "tests", root / "tools"):
        paths.extend(sorted(directory.rglob("*.py")))
    return {str(p.relative_to(root.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths if p.is_file()}


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


class Accounted(unittest.TextTestResult):
    def startTest(self, test):
        ledger["executed"].append(test.id())
        super().startTest(test)

    def addSuccess(self, test):
        ledger["passed"].append(test.id())
        super().addSuccess(test)


before = identity()
ledger["source_before"] = before
exit_code = 1
try:
    if not design.is_file() or design.is_symlink():
        raise ValueError("design is not a regular non-symlink file")
    text = design.read_text(encoding="utf-8")
    checks = {"nonempty": bool(text.strip())}
    checks.update({section: "## " + section in text for section in sections})
    for cls, methods in required.items():
        checks[cls] = f"`{cls}`" in text
        for method in methods:
            checks[f"{cls}.{method}"] = f"`{method}`" in text
    for word in ("capture_work", "reserve_work_job", "create_project_work", "sticky",
                 "safe to reboot", "safe to retire", "held-drain"):
        checks[word] = word in text.lower()
    ledger["artifact_checks"] = checks
    missing = [name for name, passed in checks.items() if not passed]
    if missing:
        raise ValueError("design artifact checks failed: " + ", ".join(missing))
    print("[admission-drain] design artifact checks passed", flush=True)
    if mode == "design":
        print("[admission-drain] DESIGN ONLY; implementation behavior not verified", flush=True)
        exit_code = 0
    else:
        # Missing, renamed and broken imports are failures, never a stage selector.
        for name in ("baton_v12.authority.drain", "baton_v12.job_manager.admission_drain"):
            importlib.import_module(name)
        module_name = "tests.job_manager.test_admission_drain"
        module = importlib.import_module(module_name)
        loader = unittest.TestLoader()
        suite = unittest.TestSuite()
        for cls_name, methods in required.items():
            cls = getattr(module, cls_name)
            if not isinstance(cls, type) or not issubclass(cls, unittest.TestCase) or cls.__module__ != module_name:
                raise ValueError(f"{cls_name}: not an owned TestCase")
            selected = loader.loadTestsFromTestCase(cls)
            tests = list(flatten(selected))
            ids = {test.id() for test in tests}
            expected = {f"{module_name}.{cls_name}.{method}" for method in methods}
            if not tests or not expected <= ids:
                raise ValueError(f"{cls_name}: missing/empty required tests: {sorted(expected - ids)}")
            suite.addTests(tests)
        if loader.errors:
            raise ValueError("test loader errors: " + repr(loader.errors))
        ids = [test.id() for test in flatten(suite)]
        ledger["collected"] = ids
        if not ids or len(ids) != len(set(ids)):
            raise ValueError("empty or duplicate test collection")
        result = unittest.TextTestRunner(verbosity=2, resultclass=Accounted).run(suite)
        ledger["failed"] = [test.id() for test, _ in result.failures]
        ledger["errors"] = [test.id() for test, _ in result.errors]
        ledger["skipped"] = [test.id() for test, _ in result.skipped]
        ledger["expected_failures"] = [test.id() for test, _ in result.expectedFailures]
        ledger["unexpected_successes"] = [test.id() for test in result.unexpectedSuccesses]
        executed = ledger["executed"]
        ledger["duplicates"] = sorted({name for name in executed if executed.count(name) > 1})
        ledger["unaccounted"] = sorted(set(ids) - set(executed))
        ledger["uncollected"] = sorted(set(executed) - set(ids))
        bad = any(ledger[key] for key in ("failed", "errors", "skipped", "expected_failures",
                  "unexpected_successes", "duplicates", "unaccounted", "uncollected"))
        if bad or not result.wasSuccessful() or set(ledger["passed"]) != set(ids):
            raise ValueError("required test accounting failed")
        ledger["implementation_verified"] = True
        exit_code = 0
except Exception as exc:
    ledger["failure"] = f"{type(exc).__name__}: {exc}"
    print("[admission-drain] FAIL: " + ledger["failure"], file=sys.stderr)
finally:
    ledger["source_after"] = identity()
    if ledger["source_after"] != before:
        ledger["failure"] = "source drift during verification"
        ledger["implementation_verified"] = False
        exit_code = 1
    ledger["duration_seconds"] = time.monotonic() - started
    ledger["exit_code"] = exit_code
    ledger["counts"] = {name: len(ledger[name]) for name in
                        ("collected", "executed", "passed", "failed", "errors", "skipped", "unaccounted", "duplicates")}
    if mode == "implementation":
        print("[admission-drain] " + json.dumps(ledger["counts"], sort_keys=True), flush=True)
    target = os.environ.get("BATON_ADMISSION_DRAIN_SUMMARY")
    if target:
        pathlib.Path(target).write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n", encoding="utf-8")
raise SystemExit(exit_code)
CHECK
