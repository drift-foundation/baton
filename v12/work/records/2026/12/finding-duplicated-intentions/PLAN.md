# PLAN: duplicated intentions (Job 07O)

## Accepted facts

- Owner standing rule, 2026-12-19: no duplicated code. Each reusable intention
  lives once, and a scan test enforces that where practical.
- The audit covers `v12/python/src` and `v12/python/tools`. See FINDING.md for
  each intention (D1-D13, G) and SITES.md for every file:line site.

## Current state

- Round 2 (2026-12-21) answered Codex review r1 (FINDING "Round 2
  corrections").
- Round 3 (2026-12-21) answers review r2 (FINDING "Round 3 corrections").
  Counts and slices are now GENERATED into SITES.md ("Sites of each duplicated
  intention" table, "Slices of the follow-up Jobs"); this PLAN copies neither.
- No product code has changed.
- Next: the copilot or owner opens the follow-up Jobs, highest risk first.

## Follow-up Jobs

Every follow-up Job uses the same shape:

- Create or promote the facility once (the first slice of a Job does this).
- Route the slice's callers (SITES.md "Slices of the follow-up Jobs") through it.
- Add the scan in `tests/manager/test_source_boundary.py` in the first slice,
  modelled on `HostGitIsTheOnlyGitSpawner`: owners, plus an exact REMAINING
  map (with a reason per entry). Each later slice lowers REMAINING; the last
  empties it.
- Run the touched test modules plus the two scans.

Slice budget: every slice touches at most 20 files IN TOTAL -- its callers,
the scan's test file, and in the first slice the facility module(s) the Job
creates or edits. `sites.py` (`JOBS`, `EXTRA`, `slices`) applies it, and
SITES.md prints each slice with its caller and touched-file totals.

Ordered by defect risk:

| # | Job (proposed name) | Intention | Facility | Slices | Scan | Notes |
|---|---|---|---|---|---|---|
| F1 | DUP-durable-write | D1 | new `baton_v12/durable.py` (`replace`, `sync_directory`), promoted from `accepted_base._durable_write` | F1a-c | yes | Also converts the non-atomic and unsynced writers: `environment._publish` (it writes in place with no replace, so no site pattern finds it; F1a carries `tools/environment.py` in its budget), and `bootstrap._publish`, `authoring_baseline._publish`, `release._write_json` in whichever slice holds their file. Closes the `account_command.py:292` short write. Directory moves stay in REMAINING with a reason. |
| F2 | DUP-sqlite-uri | D3 | `uri(path, mode)` / `readonly(path, timeout)` beside `baton_v12.records` | F2 | yes | Fixes the unquoted `file:{path}?mode=ro` at `authority/store.py:717,797`, `integration/store.py:214`. Covers the 2 `mode=rw` conversion URIs. Writers stay in the four store modules. Do it first among the store Jobs. |
| F3 | DUP-store-opening | D2 | `tools.instance.read_stores`, extended to all three stores and to the flag-chosen opener | F3a-c | yes (attribute use, called or not) | The 06A/07F failure class. |
| F4 | DUP-digest-json | D4 (digest class) | `contracts.canonical` for in-process digests; one `compact_json` keeping today's bytes for persisted digests | F4a-b (digest class only; classes are in `sites.py` `D4_CLASSES`) | yes (for digests) | First fold `job_cancellation._binding` and `stopped_settlement._binding` into one function. Transport, size-only and persisted/embedded sites are out of F4's scope unless a digest depends on their bytes. |
| F5 | DUP-exits | D5 + D5b | public `baton_v12/exits.py` (`exit`, `refusal`, `exits_of`, `attach`), promoted from `integration_retirement` | F5a-b | yes (AST: label+command dict; `.exits =` outside the facility) | `cancellation._exit` drops `str()` and `fill`. `instance_name.Refusal` holds `(label, line)` text pairs: convert to the dict form, keeping its printed lines. |
| F6 | DUP-engine-argv | D6 | `oci` printed builders (`find`, `inspect`, `stop`, `remove`) and the port | F6 | yes | **Owner decision first** (label vs name in printed finds). Keep the `integration_worker.py:1652-1655` recovery find (the name is unknown there). Touches `stage_execution.py`: run `test_stage_execution`. |
| F7 | DUP-process-runner | D7 | new `baton_v12/process.py` (bounded `run`) | F7a-b | yes | Fold first: `job_manager._engine_runner` = `single_worker._engine_run`; `writer_trust._command` ~ `writer_preflight.run`. Long-lived supervisors (`stack.py:512,1693`, `authoring_enforcement.py:374`, `provider_checks.py:255`, `stage_execution.py:8214`) stay in REMAINING with reasons. |
| F8 | DUP-git-remaining | G | `baton_v12.host_git` (exists) | F8a: `host_git.verify_commit` for `job_manager/run_replacement.py` + `tools/creation_ports.py` (4 touched files with `host_git.py` and the scan test); F8b: `integration/git_profile.py`, `source_profiles/checkout.py` (4); F8c: `tools/bootstrap.py`, `build_stamp.py`, `dogfood_operator.py`, `landlock_sweep.py`, `owner_phase_start.py`, `pool_apply.py`, `private_verifier_source.py`, `release.py`, `source_identity.py` (11). Not generated: G comes from the scan's REMAINING map. | exists | Each slice lowers REMAINING. |
| F9 | DUP-instant | D8 | new `baton_v12/instant.py` (`now_text`, `text_of`, `clock`), promoted from `authority.core._utc_now` | F9a-b | yes | Fix precision first: `%fZ` (`single_worker.py:6607`, `credential_broker.py:250`) and `provider_checks.py:467` differ from the grammar. Release-record `+00:00` (`release.py:482,770`) stays with a reason or moves with an owner ok. |
| F10 | DUP-instance-layout | D10 | `baton_v12/instance_layout.py` (`FILENAME`, store names, `layout`, `selector_path`), re-exported by `tools.instance` | F10 | yes | |
| F11 | DUP-argv-line (join with 082) | D11 | source-layer `baton_v12.command_line.line(argv)`; `command_errors.named`/`command_text` delegate | F11a-c (src first) | extend `NoHandBuiltCommandText` (SHLEX kind) | src callers may not import tools (`test_dependencies.py:107-121`). Overlaps Job 082 (14.3): schedule after 082 lands. |
| F12 | DUP-refusal-base | D12 | one refusal base that carries exits | F12a-c | yes | **Owner decision**: in scope or not. After F5 and F13. |
| F13 | DUP-refusal-helpers | D13 | `contracts.errors.refuse(...)` (src-safe); `command_errors.refused` / `command_errors.say` | F13a-e | yes | The tools slice also takes the CLI `_refused` and `_say` copies. Keep each caller's exit code (2 or 1: `command_errors.refused(message, *, code)` with `code` required) and `job_finish._say`'s human form, stream and request-id note. Low risk per site, high count. |
| F14 | DUP-file-digest | D9 | `hashlib.file_digest` behind `source_identity.digest_file` (path and descriptor) | F14 | yes | Model: `release.py:166`. Bounded or excerpting loops keep a reason. |
| F15 | (optional) SCAN-version | VERSION reads | `tools.build_stamp` (exists) | - | yes | Scan only: no `VERSION` file read outside `build_stamp`. |

## Slices

Generated: SITES.md, "Slices of the follow-up Jobs" (each slice's callers
and its touched-file total). F7 excludes `job_manager/run_replacement.py` and
`tools/creation_ports.py`: their spawns are F8a's `verify_commit`.

## Owner decisions carried

1. F6: label versus name lookup in printed Docker exits. Options: (a) keep a
   label find as the printed fallback; (b) find by name and inspect the ID
   everywhere. The `integration_worker.py:1652-1655` recovery find stays
   either way.
2. F12: whether one refusal base is in scope.
3. F4: whether persisted digests may change bytes (needs a migration) or keep
   today's form. Recommended: keep the bytes through `compact_json`.

## Recorded for later (review r1 EDGE concerns)

- `tools/account_command.py:292`: a short `os.write` is not retried before the
  registry is replaced. Closed by F1's facility; not fixed here (no code change
  in the audit).

## Ownership, evidence, blockers

- Dossier: this directory. `sites.py` generates SITES.md: the counts table,
  the budgeted slices and every file:line site.
- Files shared with other 14.3 Jobs: none. The audit adds only this dossier.
  F11 overlaps Job 082 when it runs.
- No blocker for opening F1-F5, F7-F11, F13-F15. F6 and F12 wait for the owner.
