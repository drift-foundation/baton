"""Work 028/03Q: run every verify-*.sh gate inside the real Landlock boundary.

Setting ``BATON_VERIFICATION_ISOLATION`` alone confines nothing; a sweep must
enter the boundary the worker adapter enforces. Each gate runs in its own
single-threaded runner process that prepares ``verification_isolation.Boundary``
exactly as the adapter does (same forbidden roots, a fresh verification HOME and
TMPDIR, only the adapter's declared environment keys) and enforces it before
exec. A gate that fails inside the boundary is retried once without it so a
pre-existing container failure is never attributed to isolation.

The driver writes one JSON document per sweep. 00G: inside a worker (where
`/baton/out` exists) it defaults to `/baton/out/attachments/landlock-sweep.json`,
which the worker lists in `response.json` so the manager retains it by digest;
generated evidence never enters the source proposal. Elsewhere `--output` is
required: a host-committed record (for example
`v12/python/evidence/landlock-sweep.json`) is a deliberate, explicit host act.
Logs stay under the scratch root, never in the checkout; the document retains a
bounded tail per failing gate.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[3]
# The worker response root (baton_v12.worker_response.ROOT); a module constant
# so tests can model a worker-like layout without a container.
WORKER_OUT = "/baton/out"
# The worker images' credential roots, and -- because the boundary now denies
# credentials ONLY (03Q round 3) -- the invoking user's own provider homes,
# broker root and other login stores, so a confined host sweep never reads a
# real credential. Names only; nothing here is opened.
_HOME = os.path.expanduser("~")
FORBIDDEN = ["/run/baton/credentials", "/run/baton/provider-home",
             *(os.path.join(_HOME, name) for name in (
                 ".claude", ".claude.json", ".codex", ".config/baton", ".config/gh", ".ssh",
                 ".gnupg", ".git-credentials", ".netrc", ".docker", ".aws", "baton-instances"))]
TAIL_BYTES = 4096
# Mirrors baton_v12.worker_manager.source_boundary.MEMORY_FILESYSTEMS; this
# driver runs under plain python3 outside the suites' import path.
MEMORY_FILESYSTEMS = ("tmpfs", "ramfs", "devtmpfs")


def _memory_backed(path):
    """Whether the longest mount prefix of ``path`` is a memory filesystem."""
    real = os.path.realpath(path)
    best, kind = "", ""
    try:
        with open("/proc/self/mounts") as table:
            for line in table:
                fields = line.split()
                if len(fields) < 3:
                    continue
                point = fields[1].encode().decode("unicode_escape")
                if (real == point or real.startswith(point.rstrip("/") + "/")) \
                        and len(point) >= len(best):
                    best, kind = point, fields[2]
    except OSError:
        return False
    return kind in MEMORY_FILESYSTEMS


def _given_disk_root(room):
    """The run-private disk root this gate is GIVEN (03Q).

    The boundary grants exactly this directory through the delivered
    environment names; without one the suites fall back to /var/tmp, which the
    boundary correctly denies (sqlite "unable to open database file"). When
    the sweep's own scratch is memory-backed the private root is a fresh
    0700 directory under /var/tmp instead -- still exactly one run-private
    grant, never the shared root itself.
    """
    if not _memory_backed(room):
        made = os.path.join(room, "disk")
        os.mkdir(made, 0o700)
        return made
    return tempfile.mkdtemp(prefix=Path(room).name + "-disk-", dir="/var/tmp")


def _scratch_root(chosen):
    if chosen:
        return chosen
    if os.environ.get("TMPDIR"):
        return os.environ["TMPDIR"]
    return "/scratch" if os.path.isdir("/scratch") else tempfile.gettempdir()


def _tail(path):
    try:
        raw = Path(path).read_bytes()[-TAIL_BYTES:]
    except OSError:
        return ""
    text = raw.decode("utf-8", "replace")
    # Drop a clipped first line rather than keep half of one.
    return text.split("\n", 1)[-1] if len(raw) == TAIL_BYTES else text


def _cause(returncode, stdout_tail, stderr_tail):
    """One classified line for a failing gate, from its own output."""
    lines = (stdout_tail + "\n" + stderr_tail).splitlines()
    tests = [match.group(1) or match.group(2) for match in
             (re.match(r"(?:FAIL|ERROR): (\S+)|FAILED (\S+::\S+)", line) for line in lines) if match]
    denied = next((line for line in lines if re.search(
        r"PermissionError|\[Errno 13\]|Permission denied|EACCES", line)), None)
    dependency = next((line for line in lines if re.search(
        r"ModuleNotFoundError|No module named|command not found|No such file or directory", line)), None)
    if denied:
        category = "isolation/permission-denied"
        detail = denied.strip()
    elif tests:
        category = "test-failure"
        detail = tests[0]
    elif dependency:
        category = "dependency/tooling"
        detail = dependency.strip()
    else:
        category = "other"
        detail = next((line.strip() for line in reversed(lines) if line.strip()), "")
    return {"category": category,
            "reason": f"gate exited {returncode}: {detail}"[:1024],
            "test_ids": list(dict.fromkeys(tests))[:20]}


def run_gate(gate, *, root, timeout, isolate, reader, argv=None, extra=None):
    """Run one gate (or ``argv``); the caller's process must be
    single-threaded when ``isolate`` is set because enforcement happens in
    ``preexec_fn``. ``extra`` adds environment entries the boundary does not
    grant anything for."""
    sys.path.insert(0, str(REPO / "v12" / "worker"))
    import verification_isolation

    room = tempfile.mkdtemp(prefix=f"{gate.replace('.sh', '')}-", dir=root)
    home = Path(room, "home"); home.mkdir(mode=0o700)
    private = Path(room, "tmp"); private.mkdir(mode=0o700)
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
           "HOME": str(home), "TMPDIR": str(private)}
    disk = _given_disk_root(room)
    env["BATON_V12_DISK_ROOT"] = env["BATON_V12_STACK_TEST_ROOT"] = disk
    env.update(extra or {})
    argv = argv or ["sh", f"v12/python/{gate}"]
    out_path, err_path = Path(room, "stdout"), Path(room, "stderr")
    boundary = mediator = None
    started = time.monotonic()
    try:
        if isolate:
            if reader:
                mediator = verification_isolation.ProcessAccountingReader(directory=room)
                env[verification_isolation.ACCOUNTING_VARIABLE] = mediator.address
            boundary = verification_isolation.Boundary(
                cwd=str(REPO), environment=env, pass_fds=(), forbidden=FORBIDDEN)
            env[verification_isolation.MOUNTINFO_VARIABLE] = boundary.mountinfo
        with open(out_path, "wb") as out, open(err_path, "wb") as err:
            options = {}
            if boundary is not None:
                options = dict(pass_fds=(boundary.fd,), preexec_fn=boundary.enter)
            answered = subprocess.run(argv, cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                                      stdout=out, stderr=err, timeout=timeout, **options)
        returncode = answered.returncode
        timed_out = False
    except subprocess.TimeoutExpired:
        returncode, timed_out = None, True
    finally:
        if boundary is not None:
            boundary.close()
        if mediator is not None:
            mediator.close()
        if not disk.startswith(room + os.sep):
            # The /var/tmp fallback root is gate litter, not retained logs.
            shutil.rmtree(disk, ignore_errors=True)
    seconds = round(time.monotonic() - started, 3)
    stdout_tail, stderr_tail = _tail(out_path), _tail(err_path)
    record = {"gate": gate, "isolation": bool(isolate), "status": returncode,
              "seconds": seconds, "ok": returncode == 0}
    if timed_out:
        record["cause"] = {"category": "environment/resource",
                           "reason": f"gate timed out after {timeout}s", "test_ids": []}
    elif returncode != 0:
        record["cause"] = _cause(returncode, stdout_tail, stderr_tail)
    if not record["ok"]:
        record["stdout_tail"] = stdout_tail
        record["stderr_tail"] = stderr_tail
    record["logs"] = room
    return record


def _single(options):
    record = run_gate(options.gate, root=options.root, timeout=options.timeout,
                      isolate=not options.no_isolation, reader=not options.no_reader)
    Path(options.report).write_text(json.dumps(record, indent=2) + "\n")
    return 0 if record["ok"] else 1


def _group(options):
    """One whole logical test group, `just test-group GROUP JOBS SUMMARY`,
    inside the boundary. Run this driver with the PREPARED interpreter: the
    boundary grants the driver's own `sys.prefix`, exactly as the adapter
    grants its verifier environment, and the group names it by BATON_V12_VENV.
    """
    if sys.prefix == sys.base_prefix:
        raise SystemExit("--group runs under the prepared interpreter "
                         "(python3 -m tools.environment interpreter)")
    root = tempfile.mkdtemp(prefix=f"landlock-group-{options.group}-", dir=options.root)
    summary = Path(root, "summary.json")
    argv = ["just", "--justfile", "v12/justfile", "test-group", options.group,
            str(options.jobs), str(summary)]
    record = run_gate(f"group-{options.group}", root=root, timeout=options.timeout,
                      isolate=not options.no_isolation, reader=not options.no_reader,
                      argv=argv, extra={"BATON_V12_VENV": sys.prefix})
    record["command"] = " ".join(argv)
    record["source"] = _source_identity()
    try:
        ledger = json.loads(summary.read_text())
        record["ledger"] = {key: ledger[key] for key in ledger if not isinstance(ledger[key], (list, dict))}
    except (OSError, ValueError):
        record["ledger"] = None
    Path(options.output).write_text(json.dumps(record, indent=2) + "\n")
    print(f"[sweep] group {options.group}: {'pass' if record['ok'] else 'FAIL'} "
          f"({record['seconds']}s); report at {options.output}", flush=True)
    return 0 if record["ok"] else 1


def _spawn(gate, *, root, report, timeout, isolate, reader):
    argv = [sys.executable, "-B", __file__, "--gate", gate, "--report", str(report),
            "--root", root, "--timeout", str(timeout)]
    if not isolate:
        argv.append("--no-isolation")
    if not reader:
        argv.append("--no-reader")
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _drive(options):
    gates = sorted(path.name for path in (REPO / "v12" / "python").glob("verify-*.sh"))
    excluded = [one for one in options.exclude.split(",") if one] if options.exclude else []
    missing = sorted(set(excluded) - set(gates))
    if missing:
        raise SystemExit(f"excluded gates do not exist: {', '.join(missing)}")
    gates = [one for one in gates if one not in excluded]
    root = tempfile.mkdtemp(prefix="landlock-sweep-", dir=_scratch_root(options.root))
    pending = list(gates)
    running, results = {}, {}
    started = time.monotonic()
    while pending or running:
        while pending and len(running) < options.jobs:
            gate = pending.pop(0)
            report = Path(root, gate + ".json")
            running[gate] = (_spawn(gate, root=root, report=report, timeout=options.timeout,
                                    isolate=True, reader=not options.no_reader), report)
        done = [gate for gate, (child, _) in running.items() if child.poll() is not None]
        if not done:
            time.sleep(0.5)
            continue
        for gate in done:
            child, report = running.pop(gate)
            if report.exists():
                results[gate] = json.loads(report.read_text())
            else:
                results[gate] = {"gate": gate, "isolation": True, "status": None, "ok": False,
                                 "cause": {"category": "environment/resource",
                                           "reason": f"sweep runner exited {child.returncode} without a report",
                                           "test_ids": []}}
            state = "pass" if results[gate]["ok"] else "FAIL"
            print(f"[sweep] {gate}: {state} ({results[gate].get('seconds', '?')}s)", flush=True)
    # A failure inside the boundary is retried once without it, so a
    # pre-existing container failure is never attributed to isolation.
    for gate, record in results.items():
        if record["ok"]:
            continue
        report = Path(root, gate + ".baseline.json")
        child = _spawn(gate, root=root, report=report, timeout=options.timeout,
                       isolate=False, reader=False)
        child.wait()
        baseline = json.loads(report.read_text()) if report.exists() else {"ok": False, "status": None}
        record["unisolated"] = {"status": baseline.get("status"), "ok": baseline.get("ok", False)}
        record["pre_existing"] = not baseline.get("ok", False)
        print(f"[sweep] {gate}: unisolated rerun "
              f"{'pass' if baseline.get('ok') else 'FAIL'} -> "
              f"{'pre-existing' if record['pre_existing'] else 'isolation-caused'}", flush=True)
    document = {
        "purpose": "Work 028/03Q acceptance: every v12/python/verify-*.sh gate run inside the real Landlock verification boundary.",
        "boundary": "verification_isolation.Boundary enforced via preexec_fn; adapter-shaped environment (PATH, HOME, TMPDIR); forbidden roots " + ", ".join(FORBIDDEN),
        "reader": "disabled" if options.no_reader else "process-accounting reader served from the runner",
        "host": {"kernel": os.uname().release, "python": sys.version.split()[0]},
        "command": "python3 -B v12/python/tools/landlock_sweep.py",
        "jobs": options.jobs,
        "timeout_seconds": options.timeout,
        "seconds": round(time.monotonic() - started, 3),
        "source": _source_identity(options.output),
        "gates": [results[gate] for gate in gates],
        "excluded": [{"gate": gate, "cause": options.exclude_reason} for gate in excluded],
        "passed": sum(1 for record in results.values() if record["ok"]),
        "failed": sorted(gate for gate, record in results.items() if not record["ok"]),
    }
    output = Path(options.output)
    output.write_text(json.dumps(document, indent=2) + "\n")
    print(f"[sweep] {document['passed']}/{len(gates)} gates passed under isolation; "
          f"document at {output}", flush=True)
    return 0 if not document["failed"] else 1


def _source_identity(output=None):
    """HEAD plus a digest of the uncommitted change set the gates ran on.

    A sweep of a candidate applied over a base must name both: HEAD alone
    would attribute the evidence to the base. The digest covers the tracked
    diff and every untracked, unignored file, excluding this document itself.
    """
    import hashlib
    evidence = "v12/python/evidence/landlock-sweep.json"
    if output is not None:
        try:
            evidence = str(Path(output).resolve().relative_to(REPO))
        except ValueError:
            pass
    try:
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=30)
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain=v1"],
                               capture_output=True, text=True, timeout=30)
        tracked = subprocess.run(["git", "-C", str(REPO), "diff", "--binary", "HEAD", "--", ".", f":(exclude){evidence}"],
                                 capture_output=True, timeout=60)
        untracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z", "--others", "--exclude-standard"],
                                   capture_output=True, timeout=60)
    except OSError:
        return {"head": "unknown", "dirty": None}
    digest = hashlib.sha256(tracked.stdout)
    added = sorted(name for name in untracked.stdout.decode().split("\0") if name and name != evidence)
    for name in added:
        digest.update(b"\0" + name.encode() + b"\0")
        try:
            digest.update((REPO / name).read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
    changed = [line[3:] for line in dirty.stdout.splitlines() if line[3:] != evidence]
    return {"head": head.stdout.strip(), "dirty": bool(changed),
            "change_sha256": digest.hexdigest() if changed else None,
            "changed_paths": len(changed)}


def _default_output():
    """Inside a worker: its response attachments; elsewhere none (explicit)."""
    if not os.path.isdir(WORKER_OUT):
        return None
    attachments = Path(WORKER_OUT, "attachments")
    attachments.mkdir(exist_ok=True)
    return str(attachments / "landlock-sweep.json")


def _host_command(options):
    """The exact pasteable host command, keeping the caller's --group/--root."""
    import shlex
    argv = ["python3", "-B", str(REPO / "v12/python/tools/landlock_sweep.py")]
    if options.group:
        argv += ["--group", options.group]
    if options.root:
        argv += ["--root", options.root]
    argv += ["--output", str(REPO / "v12/python/evidence/landlock-sweep.json")]
    return shlex.join(argv)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--gate", help="run exactly one gate and write --report")
    parser.add_argument("--report", help="single-gate JSON report path")
    parser.add_argument("--group", help="run one whole test group confined; write --output")
    parser.add_argument("--root", default=None, help="scratch root for homes and logs")
    parser.add_argument("--output", default=None,
                        help="sweep document path; defaults to the worker's response attachments "
                             "inside a worker, and is required elsewhere (a host record is explicit)")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--no-isolation", action="store_true")
    parser.add_argument("--no-reader", action="store_true")
    parser.add_argument("--exclude", default="", help="comma-separated gates not run; recorded with --exclude-reason")
    parser.add_argument("--exclude-reason", default="excluded by the invoking task")
    options = parser.parse_args(argv)
    if options.gate:
        if not options.report:
            parser.error("--gate requires --report")
        return _single(options)
    if options.output is None:
        options.output = _default_output()
        if options.output is None:
            parser.error("--output is required outside a worker (a host-committed record is a "
                         "deliberate host act); run: " + _host_command(options))
    options.root = _scratch_root(options.root)
    if options.group:
        return _group(options)
    return _drive(options)


if __name__ == "__main__":
    raise SystemExit(main())
