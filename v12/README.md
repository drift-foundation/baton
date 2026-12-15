# Baton v12

Baton schedules engineering work across a pool of workers and records each Job’s progress from nomination through review and integration.

- [Using Baton effectively](docs/effective_baton/README.md) — how-to index for operators.
- [Stack guide](docs/STACK.md) — install and operate an instance.
- [System design](docs/DESIGN.md) — the specification for v12 behavior.

## Installation and releases

> **Status.** The release channel below is the agreed target (owner, 2026-12-15), built as Job 04A.
> `just build <sha>`, `just release <version>`, `just deploy`, `just releases` and `just channel`
> exist (`python/tools/release.py`), and `identity` reports `release`: the version, `staged <id>` or
> `dev build`. No release has been cut yet. `just deploy` replaces only the runtime; worker images
> are built and recorded in the manifest but are still moved with `upgrade-runtime --worker-images`
> ([Stack guide](docs/STACK.md)), and a store conversion is still the new runtime's `upgrade`
> (deploy refuses and prints that command).

### What a release is

A Baton build is a self-contained frozen bundle: `distro/baton-v12-stack` (an x86-64 executable)
plus `distro/_internal/` (its own Python interpreter and every pinned dependency). It needs no
system Python, virtualenv or pip on the target.

A **release** is one such build, certified and stored read-only under a version:

```
~/opt/baton/staged/snapshots/<ts>-baton-<sha8>/      every build; dev instances may deploy these
~/opt/baton/releases/<version>/                      certified, read-only
    baton-<version>-linux-x86_64.tar.gz              the distro/, sorted entries, fixed mtimes
    MANIFEST.json                                    version, commit, tree, certifying evidence,
                                                     broker contract version, store schema versions,
                                                     worker image digests
    evidence.json                                    the certifying test-all evidence (below)
    SHA256SUMS
~/opt/baton/releases/current -> <version>            the highest certified version
```

Versions look like `12.0.0-rc.1`. A release is cut only from a clean, committed `main` HEAD
whose **full `just test-all`** is green for exactly that tree: every group the commit's
`tools/parallel_test.py` declares in `GROUPS` (all nine today, the engine, packaged and
supervised groups and the required engine cases included), with no skip outside its
`OPTIONAL_SKIPS` (owner ruling 2026-12-15). Routine integration batches stay at five groups and
certify nothing. The owner then tags the release.

`just release <version>` does all of it, in order:

1. Refuses unless the repository is on `main` with a clean, committed HEAD, naming the fix.
2. Runs `just test-all` on that commit in a disposable clone and records
   `~/opt/baton/evidence/<tree>.json` (`baton.v12.batch-evidence/2`) from that run's own log,
   ledger (`.summary.json`) and source identity (`.source.json`, `.source-after.json`; kept under
   `evidence/runs/<tree>-<ts>/`). The identity header must name the tested commit with zero
   changed files and the same content digest before and after the run; each group's collected,
   started and passed counts and skips are recorded, and every file is bound by SHA-256. If valid
   green evidence for this tree already exists with unchanged files, it is reused (and says so);
   `--retest` reruns it.
3. Builds the commit into `staged/` (or reuses a clean staged build of it), then packages and
   checksums it into `releases/<version>/` read-only.
4. Prints `git tag -a v<version> <sha>` for the owner. It never tags or pushes.

`just batch-evidence <test-all.log> <checkout>` records a manual `test-all` run the same way; it
is a debugging aid, not a release step.

### Channels

Each instance records its channel in `instance.json` (`bootstrap --channel`, or later
`just channel <instance> dev|release`); a selector without the member is read as `dev`:

- `dev` — may deploy any staged build (the Baton development instance).
- `release` — accepts certified releases only, and upgrades only when its operators choose.

Deploying to one instance never stops, restarts or upgrades another.

### Recipes (Job 04A)

| Recipe | Does |
| --- | --- |
| `just build <sha>` | Builds the exact commit into `staged/`. |
| `just release <version> [--retest]` | Refuses unless `main` is clean and committed; runs (or reuses) a green full `just test-all` of that tree, builds it, writes `releases/<version>/` read-only with manifest and checksums, and prints the `git tag` command for the owner to run. |
| `just deploy <instance> <version\|staged-id>` | Verifies the checksum, refuses while anything is executing, then stop → `upgrade-runtime` → start, and checks `identity` against the manifest. Refuses a staged build on a `release` instance, and refuses a version older than the stores' schema (naming the converter). |
| `just releases` | Lists versions, which instance runs which, and compatibility. |
| `just batch-evidence <log> <checkout>` | Debug: records a `just test-all` run as evidence for the tree it tested. |
| `just channel <instance> dev\|release` | Records an instance's channel. |

The release root is `BATON_RELEASE_ROOT` (default `~/opt/baton`); instances are looked up under
`BATON_INSTANCES_ROOT` (default `~/baton-instances`).

Rollback is `just deploy <instance> <older-version>`, within the store-schema limit above.

### A second instance on the same machine

Another team can run its own instance beside ours on one machine:

```
~/baton-instances/
    <ts>/              current -> it     Baton development (channel: dev)
    <team>-<ts>/                         the team's instance (channel: release)
```

1. Unpack a release and run its `bootstrap` with `--destination ~/baton-instances/<team>-<ts>`,
   naming the team's project and repository, a worker pool capped so both instances' combined load
   fits the provider accounts, the **shared broker root**, and `channel: release`.
2. Register the team and project in that instance's catalog and run `just provider-checks` from it;
   it must list the same broker sources.
3. The team operates its own stack and TUI, always naming its instance explicitly
   (`--instance ~/baton-instances/<team>-<ts>/instance.json`); the `current` symlink is ours.

**Credentials.** Subscription OAuth refresh tokens rotate on every refresh, so each provider
account must have exactly one refresher. Instances on one broker root serialize refreshes per
account through the broker's lock and give workers access tokens only
([Broker accounts](docs/BROKER-ACCOUNTS.md)). Run both instances as the same user on the same
broker root, and never log in to those accounts anywhere else. The broker root is a versioned
contract (`BROKER_CONTRACT_VERSION` in `python/tools/broker_contract.py`, currently 2, recorded in
each release's MANIFEST.json): releases on either side must keep working with
it, and a release that finds a newer, incompatible contract refuses rather than rewriting it. Each
instance's credential-source registry names the root as `broker_root`, `just provider-checks` prints
it, and a second copy of an account's login in a known instance location is refused with its path
and fix ([runbook: adding a second instance on this box](docs/BROKER-ACCOUNTS.md#adding-a-second-instance-on-this-box)).

**Kept separate per instance:** stores, state, logs, worker container names and networks,
workspace and scratch roots. Worker images are shared by digest.
