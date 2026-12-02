# Retained deterministic qualification evidence

Work: `f86a9f41-W78620705101000167839171329249840152651`.
Date: 2026-12-02. No field deployment or live provider was accessed.

| Run | Collected | Executed | Passed | Failed | Skips/errors/unrun | Seconds |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| Requested Claude modules, final | 403 | 403 | 403 | 0 | 0/0/0 | 87.441 |
| Registry/input checks | 8 | 8 | 8 | 0 | 0/0/0 | 3.488 |
| Requested Claude modules, initial | 403 | 403 | 402 | 1 | 0/0/0 | 88.750 |

`header.json` records interpreter, lock digest, base HEAD, commands and scope.
`claude.log`, `registry.log` and their summaries retain the final checks.
The JSON summaries reconcile independent unittest collection to verbose
`just test-one` IDs and results; they are not parallel-runner accounting.
`source.json` and `source-after.json` are identical content-bound identities
captured during/after the final run. Source code was unchanged throughout it.
This guide and evidence directory were added afterward and are not included
in that tested-source identity.

`initial.log`, `initial.summary.json` and `initial.source.json` preserve the
failed run before the standalone AdapterCase fixture suppressed the ambient
native Job inbox. The existing prompt assertion remains unchanged. The
registry run also preceded that fixture-only correction; registry inputs did
not change afterward. No product inbox behavior was altered.

`focused.log` retains the passing four-test qualification iteration (2.620s).
Exploratory focused runs found fixture-only issues before it: incompatible
image-reference/profile identity (1.649s), bytes returned to a text credential
seam (31.999s), a missing sweep timestamp (1.551s), and the same credential
seam exposed by synchronous dispatch (2.266s). These were corrected without
weakening acceptance; the final two-module run exercises the final cases,
including the added free cross-provider preference subcase. Exploratory logs
were overwritten; these durations come from their observed unittest summaries.
Total measured test duration across these eight runs is 219.764s. Setup and
inspection time are not included; their duration was not measured.

The fixture runtime/image/provider identities are synthetic. Installed byte
comparison, pool admission/dispatch and the actual Claude adapter/review flow
are complementary tests, not one field run. See the
[qualification and rollout guide](../../CLAUDE-IMPLEMENTATION-QUALIFICATION.md)
for the remaining field checks and rollback limits.
