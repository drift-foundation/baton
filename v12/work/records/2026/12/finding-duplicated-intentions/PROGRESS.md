# PROGRESS: duplicated intentions (Job 07O)

## 2026-12-20, baton.claude (host fixer), round 1

- Read-only audit of `v12/python/src` and `tools` at released 12.14.2
  (e6b5dc430).
- Ran the existing scans read-only for their remaining sites: Git REMAINING
  (57 sites in 13 modules) and the status DECIDERS (4).
- Swept 12 further intentions by grep and read the code at each site.
  `SITES.md` was generated with `sites.py` (from `v12/python`:
  `python3 -I <dossier>/sites.py > SITES.md`).
- Wrote FINDING.md (observations, facilities, scan feasibility) and PLAN.md
  (14 follow-up Jobs ordered by risk, and 3 owner decisions).
- No product code or tests were changed. The dossier under `v12/work/` is
  excluded from the maintained-docs scan (`test_cli_help` skips `work/`).

## 2026-12-21, baton.claude (host fixer), round 2

- Answered Codex review r1 (`reviews/07O/review-2026-12-21T02-56-36Z-r1.md`),
  every NORMAL-PATH finding:
  - `sites.py` now works on the AST. It counts multiline exits,
    `Path.replace`, conditional openers and directory-fsync helpers, and it
    classifies D1, D3, D4, D6, D8 and D10 by kind. SITES.md was regenerated.
  - FINDING: corrected counts (Git 59, D2 99, D3 8 read-only of 29). Fixed
    misclassifications (`mode=rw`; `custody.py:821` finds by name; `.000Z`
    matches the grammar; `release.py:166` already uses `file_digest`). Added
    D13 (refusal assembly). Each item is logged under "Round 2 corrections".
  - PLAN: every Job is sliced to <= 20 files with its callers named. F7
    (process runner) is split from F8a (`host_git.verify_commit`). F11 uses
    the source-layer `command_line` renderer. Added F13 (refusal helpers).
    Renumbered: file digest is F14 and the VERSION scan is F15.
- Review EDGE items:
  - The `account_command` short write is recorded for later (PLAN; F1 closes
    it).
  - The F13/F14/F15 VERSION pointer is fixed.
  - The `integration_worker` recovery find is preserved in F6.
  - The bytecode remark goes in the report.
- Still no product code or test changes.

## 2026-12-21, baton.claude (host fixer), round 3

- Answered Codex review r2 (`reviews/07O/review-2026-12-21T03-28-09Z-r2.md`),
  every NORMAL-PATH finding (FINDING "Round 3 corrections" lists each one).
- Change of tactic: counts and slices are generated into SITES.md by
  `sites.py`. FINDING and PLAN copy no count, so they cannot drift from it
  again.
- Slices are budgeted on all touched files: callers, the scan test file, and
  in the first slice the facility.
- D4 is classified per site by reading each consumer (`D4_CLASSES`). An
  unlisted site prints as UNCLASSIFIED; there are none now.
- EDGE items done in scope: the `instance_name.py:333,443` joins (D10) and
  `job_finish._say`'s extra behaviour (D13), which is classified apart and
  preserved.
- Still no product code or test changes.
