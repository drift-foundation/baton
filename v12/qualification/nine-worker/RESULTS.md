# Qualification result — 2026-12-04

Producer verification of the retained nine-worker implementation and the bounded
in-flight regression. Approved design: `48abfea211309f18f67f053820ae671f371c1161`;
retained implementation input: `0874dee27f97a04f2ac33ea2182c6246a924cfe4`.
This supersedes the prior producer summary. No field activation, live provider
qualification or independent acceptance is claimed.

## Final executable-byte verification

| Selection | Collected | Executed | Passed | Seconds |
|---|---:|---:|---:|---:|
| approved | 36 | 36 | 36 | 247.910 |
| workflow | 51 | 51 | 51 | 275.904 |
| focused | 626 | 626 | 626 | 178.761 |
| providers | 161 | 161 | 161 | 149.924 |
| in-flight | 6 | 6 | 6 | 58.951 |
| matrix | 10 | 10 | 10 | 774.865 |

**848 distinct tests passed**. The approved selection repeats workflow tests;
in-flight repeats six matrix cases. Zero failures, errors, skips, duplicate ids,
unaccounted tests or source drift in these final runs.

Tested content identity (HEAD, changed v12 bytes and declared inputs):
`e16d0a7aa1ec5b90b92b2b2883b9f436e1ade316bb3ac45754fa6ff8c9e17d0b`.
All six runs have identical before/after identity. Only this result document was
updated afterward; executable source, tests and reproduction runner are unchanged.

The exact approved command passed as **producer evidence**:

```sh
sh -ec 'cd v12 && just test-one tests.tools.test_design_approval tests.tools.test_sticky_worker_assignment'
```

Independent verifier execution remains blocked by its `noexec` temporary mount
and absent hash-locked prepared interpreter inside verifier HOME. The reviewer
classified both as layout/image defects (sequence 32438); repair is separately
selected. See [VERIFIER-DIAGNOSIS.md](VERIFIER-DIAGNOSIS.md) for the reproduced
failure, retained diagnosis digests and tmpfs fixture-root recheck. The earlier
uncaptured failure remains unattributed. No credential-boundary workaround,
ambient interpreter, command rewrite, test removal or deployment change was used.

## Simultaneous simulated provider calls

Each of codex-default, codex-pushcoin and Claude passes both its concurrent case
and its serial negative control. Real creation and dispatch deliver two commands
to distinct designer/implementer workers on separate Jobs sharing one synthetic
subscription profile. Worker turns run in separate processes at the normal fake
provider boundary; distinct principals, homes and checkouts are asserted.

Concurrent event order is `entered, entered, progress, progress, returned,
finished, returned, finished`. Both progress events write observable checkout
bytes while both calls remain in flight. Serial controls finish one turn before
starting the next and yield zero overlapping progress with the same detector.
Both turns finish with status zero. Message waits and process cleanup are bounded;
no sleep-based timing or live throughput inference establishes overlap.

## Logical workload results (separate from in-flight evidence)

| Workflow | Pool | Completed Jobs | Logical ticks | Peak unsettled attempts | Peak progress events per tick |
|---|---:|---:|---:|---:|---:|
| implementation-review/3 | 3 | 6/6 | 20 | 2 | 2 |
| implementation-review/3 | 9 | 6/6 | 9 | 4 | 4 |
| design-code/2 | 9 | 9/9 | 24 | 6 | 6 |
| design-code/1 | 3 | 9/9 | 56 | 2 | 2 |

The ordinary six-Job runs freeze identical source and scripted inputs. The new
design pipeline exercises all nine workers. Its logical progress events cover
all three subscriptions. Provider calls in these workload traces run sequentially:
logical overlap does not establish simultaneous in-flight calls. The separate
regression above supplies that evidence. Completed Jobs have finished required
stages and independent reviews; human integration remains separate.

The legacy design-code/1 baseline retains one implementation assignment across
design and code and is not an identical-semantics speed comparison. A three-worker
pool refuses design-code/2 before provider launch.

## Inputs, retention and reproduction

Affected groups: `tools-pure`, `job_manager`, `manager-pure`. The new six cases
extend the registered `test_nine_worker` module; `create_second` accepts optional
profile pins so each shared subscription is tested through ordinary admission.
Existing required assertions and template expectations remain intact.

From the repository root, with the prepared interpreter and disk-backed scratch:

```sh
python3 v12/qualification/nine-worker/run.py approved /scratch/nine-reproduce/approved
python3 v12/qualification/nine-worker/run.py workflow /scratch/nine-reproduce/workflow
python3 v12/qualification/nine-worker/run.py focused /scratch/nine-reproduce/focused
python3 v12/qualification/nine-worker/run.py providers /scratch/nine-reproduce/providers
python3 v12/qualification/nine-worker/run.py matrix /scratch/nine-reproduce/matrix
```

Use new output directories. Matrix includes the six in-flight cases; select
`in-flight` to reproduce just those. No full suite or engine checkpoint is selected.
Frozen workload source: `2336744c2f014a54491b45e840ce7b63b978b4c8`.
Scripts, fixed Git dates, Job ids and polling policy live in `test_nine_worker`;
pool/provider fixtures live in `NineWorkerCase`. Safe configurations, contexts,
verdicts and event traces are retained in `workloads.json` and `in-flight.json`.

| Workflow / pool | Inputs digest | Configuration digest |
|---|---|---|
| implementation-review/3 / 3 | `sha256:242c06abd2243568b084838f6ee4534978b519b7dc46ef214d4bf8ddf1691165` | `sha256:d613df058b60375ec3de1861dd5d3654a8b8b843e2ffa3ae291df49c284274f7` |
| implementation-review/3 / 9 | `sha256:242c06abd2243568b084838f6ee4534978b519b7dc46ef214d4bf8ddf1691165` | `sha256:2181b2a392a4dffa6a46683b41e7e894d334d480007c98b7504483d35be71a5c` |
| design-code/2 / 9 | `sha256:e42abb4ff12918b2a1011ebb2cedbb37495893cd30a32678289635ee3538287b` | `sha256:2181b2a392a4dffa6a46683b41e7e894d334d480007c98b7504483d35be71a5c` |
| design-code/1 / 3 | `sha256:e42abb4ff12918b2a1011ebb2cedbb37495893cd30a32678289635ee3538287b` | `sha256:d613df058b60375ec3de1861dd5d3654a8b8b843e2ffa3ae291df49c284274f7` |

Raw logs, JSON ledgers, headers, before/after source identities and digest manifests
are outside the product change under `/scratch/nine-resume/<selection>/`.
Preserve those scratch directories separately if raw retention beyond this worker
is required. Prior-attempt diagnosis artifacts are referenced by their retained
digests; this continuation does not claim to have regenerated them.

| Selection | SHA-256 of digests.json | SHA-256 of ledger.json |
|---|---|---|
| approved | `91e7c6694f05572ed3b3500e9d45291aec47e7b22fe930f6f906e81cb4cc2395` | `571c94c8879bc55f81d7fa2bf0a5f09488540327f807b8f0b50a026d369a4929` |
| workflow | `7a84700b09cd4ec5846a76bab11373757d009f83b63409b149258a838519c92b` | `d51920d31b0d4bfef6d52138409416da34c4e4b237cf4a4ca900df641aecd326` |
| focused | `ecbd803b8dcf538c5a641007d3b1c76892b7c0a58ca7c7ddc765657746d436ec` | `1b2de2dbd5d3fd7619efc406f40df076d5e2121e2107538a4c9078d00aa7cd74` |
| providers | `99325fa8be04a2d88610c1f11302bf1babd609bbfe5c65457a8aa122644b97bd` | `68cd4426911d118f19c369a7373952919adaed2b12664d749b6ee82ca781656c` |
| in-flight | `798b29caf2fe4224af4f8b65e8e35d5b7e96ab58df00d4ecf0e40121751e43a1` | `9a7d5ce4003aaceec1b3351c916d2bed2ba44cec328063d9301dd4e781746083` |
| matrix | `0e598539faf61dfedef6b4df418ada7107ee9f6e4cf7ab3cd048f88572185067` | `b2f6fd1b9bb4b7e0649121030f1d66a5f8ce91fff95a738209a22ba5ef06c685` |

Exploratory runs `in-flight-first`, `in-flight-second`, and `in-flight-third`
remain in scratch. They exposed fixture allocation-key, restart-root lookup and
JSON-serialization mistakes, corrected before the final runs. Two exploratory
runs also record source drift during editing; none is counted as qualification.
