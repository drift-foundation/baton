# Project source and worker scaling verification

Candidate base: `f778a3d855bccfed8ca7ef5f7cc32c5060266d63`. Patch intentionally uncommitted.
Source content digest before/after the retained runs: `030ada941e15fb29a40d2502e27fefcbf8b8360161889d674582bc6c67635458`.
The source documents identify the ten changed implementation, test and documentation
files. This evidence directory was copied in afterwards and is not part of its own
source hash. No tested code changed during those runs.

## Results

- Required selection: 24 collected/executed/passed; 38.423 seconds test time, 38.693 seconds including setup and command startup. Exact selected setup/test command, with `TMPDIR=/scratch`, `BATON_V12_VENV=/scratch/venv`, `umask 022`.
- Focused regressions: 304 collected/executed/passed; 29.459 seconds test time, 29.738 seconds wall time.
- Zero failures, errors, skips, duplicate IDs or unrun collected cases. See `ledger.json`, per-run collection files, logs, command records and `header.json`.
- Affected logical groups: tools-pure, manager-pure, job_manager. Named `just test-one` selections only; no full suite, engine gate or live model run. Durations describe retained runs, not cumulative development time.

## Acceptance evidence

`launches.json` retains manager allocations and simulated engine launch vectors:
two implementation workers already running, expansion to ten simultaneously running
distinct implementation workers, ten isolated real Git workspaces at the admitted
revision, unchanged initial attempts and sticky assignments, then ten scripted
provider turns. Existing independent reviewer/integrator fixture lanes remain
installed. One additional Job targeting an occupied worker receives no allocation
or launch. Manager recomposition does not duplicate active attempts. The source
HEAD advances during expansion; all Job workspaces remain at the admitted base.

The joined module also nominates an existing parked Work on the alternate worker,
replays its receipt after restart, rejects changed or omitted project-source bindings,
rejects a foreign checkout with the same commit before Git checkout/fetch, and
recovers an interrupted admission using its original revision despite changed defaults.
The catalog contains one registered project throughout the pool-expansion case.

Admission, Authority, Job/control stores, scheduling, workspace ownership and Git
materialization are real. The container engine and in-worker providers are deterministic
fixtures; launch evidence does not claim Docker confinement, live authentication,
model judgment or qualified provider conversation restoration. Scripted outputs are
synthetic and are not accepted candidates. Runtime directories in the report were
disposable fixtures and were cleaned after their observations were retained.

## Review notes

ProjectAdmission selects the registered source independently of the worker.
The manager freezes source/project/revision with the admission reservation;
bootstrap retains that binding and preserves newly admitted pool capacity when
publishing subsequent Jobs. Stage preparation compares the deployment binding
against the durable admission before materializing the private line.
Legacy admissions retain their previous source semantics.

Test expectation changes preserve defect coverage: corrupt Git HEAD now fails
at the earlier source-ownership check, with the fatal presence-query assertion
retained separately. Label-recovery tests explicitly inject the missing-binding
answer instead of relying on the old accidental first-Job /1 publication failure.
Those exploratory failures were corrected before the retained passing runs.
