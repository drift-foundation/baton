# Terminal Job archive verification

Candidate based on `7e457ef7c73024e72bd0fc58a2cc2d78321942c8`.
Affected logical groups: `tools-pure`, `job_manager`.

The owner CLI adds `manager archive-job` and `manager restore-job`, addressed
by Job UUID with an explicit retry operation identity. The installed owner
boundary authenticates both commands. Decisions append to the existing Job
operation journal; journal order determines current visibility. No migration,
execution transition, deletion or receipt replacement occurs. Status carries
all Jobs and their archive state. Operator lists filter that state, and the TUI
cycles visible/archived/all with `a`. Direct lookup remains available. The
backlog join retains known Job identities so a hidden Job does not reappear as
an apparently unjoined Work.

`tests.tools.test_terminal_job_archive` adds five deterministic tests using
real disposable stores and the installed owner CLI, with an inert runtime.
Coverage includes two closed Jobs, selective archive, reopening read-only stores,
restore, exact retries and conflicting operation reuse, preserved closure and
cancellation receipts, retired ordinary Jobs, rejected open/unknown/non-UUID
Jobs, authenticated writes, CLI/TUI filters, direct lookup, and parked Work
visibility. No live provider or engine was used. No existing test expectations
were weakened. The module is registered once in the parallel tools-pure group.
Its inherited manifest-vector input is declared in the registry.

## Final focused run

Prepared interpreter `/scratch/venv/bin/python`, `TMPDIR=/scratch`, from `v12/`:

```sh
just test-one tests.tools.test_terminal_job_archive tests.tools.test_job_tui tests.tools.test_parallel_runner.TheRealRegistryDescribesTheRealTree tests.tools.test_parallel_runner.TheGroupsAreAnExactPartitionOfTheRealTree
```

57 collected, 57 executed, 57 passed; zero skips, failures, errors or unrun tests;
3.830 seconds reported by unittest. The required two modules account for 46
of these tests. `acceptance.log`, `acceptance.summary.json`, `header.json`, and
`source-before.json`/`source-after.json` retain the evidence. Source identity
is unchanged across this run and includes declared external inputs. Evidence
files themselves are outside its explicitly named source scopes. This is
focused unittest accounting, not a full-suite checkpoint or the parallel runner's
standard accounting output. `git diff --check` passed.

## Broader check and baseline limitation

`broader-focused.log` selected the two required modules plus
`tests.tools.test_job_viewer`, `tests.tools.test_job_observation`,
`tests.job_manager.test_status`, `tests.job_manager.test_store_readonly`, and
`tests.tools.test_parallel_runner`: 435 executed, 433 passed, two failed, no
skips/errors, 52.111 seconds. The failures are:

- `tests.tools.test_job_viewer.TheRealObservationReaderReachesTheView.test_a_foreign_job_still_refuses_against_the_real_reader`
- `tests.tools.test_job_viewer.TheRealObservationReaderReachesTheView.test_the_view_renders_the_real_model_free_completion`

Both fail in `tests/tools/test_stage_execution.py:9929` while preparing pending
judgments: zero judgment workers instead of three. They fail before the viewer
read/render under test. Both reproduced unchanged on the base export, as retained
in `base-viewer-failures.log` (two failures, 18.967 seconds). The base was exported
with `git archive HEAD v12` to `/scratch/archive-base`, plus the unchanged declared
manifest `vectors.json` input at its original relative path. The first base run
without that input failed fixture setup; it supplied no baseline conclusion.
The export is disposable and reproducible from the base and declared input.
No correction to this pre-existing integration fixture is included.

The broader run preceded only the addition of the new module's consumed-input
consumer annotation in the registry; its log is diagnostic evidence, not the
content-bound final acceptance ledger. Initial development logs retain two
missing-Snapshot-timestamp test errors (44 tests, 3.626 seconds), then a test's
incorrect UUID ordering assumption (46 tests, 3.734 seconds). Those test setup
issues were corrected before final acceptance; no product assertion was removed.
