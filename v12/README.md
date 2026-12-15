# Baton v12

Baton schedules engineering work across a pool of workers and records each Job’s progress from nomination through review and integration.

- [Using Baton effectively](docs/effective_baton/README.md) — how-to index for operators.
- [Stack guide](docs/STACK.md) — install and operate an instance.
- [System design](docs/DESIGN.md) — the specification for v12 behavior.

## Installation and releases

> **Status.** The release channel below is the agreed target (owner, 2026-12-15) and is being
> built as Job 04A. Until it lands, an instance is installed with `bootstrap` and upgraded with
> `upgrade-runtime --distro <built distro>` ([Stack guide](docs/STACK.md)); `just release`,
> `just deploy` and `just releases` do not exist yet.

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
    SHA256SUMS
~/opt/baton/releases/current -> <version>
```

Versions look like `12.0.0-rc.1`. A release is cut only from a clean `main` commit whose full
test batch is recorded green for exactly that tree; the owner then tags it.

### Channels

Each instance records its channel in `instance.json`:

- `dev` — may deploy any staged build (the Baton development instance).
- `release` — accepts certified releases only, and upgrades only when its operators choose.

Deploying to one instance never stops, restarts or upgrades another.

### Recipes (planned, Job 04A)

| Recipe | Does |
| --- | --- |
| `just build <sha>` | Builds the exact commit into `staged/`. |
| `just release <version> <sha>` | Refuses unless `main` is clean, `<sha>` is on `main` and a green full batch is recorded for its tree; copies the staged build to `releases/<version>/` read-only, writes the manifest and checksums, and prints the `git tag` command for the owner to run. |
| `just deploy <instance> <version\|staged-id>` | Verifies the checksum, refuses while anything is executing, then stop → `upgrade-runtime` → start, and checks `identity` against the manifest. Refuses a staged build on a `release` instance, and refuses a version older than the stores' schema (naming the converter). |
| `just releases` | Lists versions, which instance runs which, and compatibility. |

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
contract (`BROKER_CONTRACT_VERSION`, currently 2): releases on either side must keep working with
it, and a release that finds a newer, incompatible contract refuses rather than rewriting it. Each
instance's credential-source registry names the root as `broker_root`, `just provider-checks` prints
it, and a second copy of an account's login in a known instance location is refused with its path
and fix ([runbook: adding a second instance on this box](docs/BROKER-ACCOUNTS.md#adding-a-second-instance-on-this-box)).

**Kept separate per instance:** stores, state, logs, worker container names and networks,
workspace and scratch roots. Worker images are shared by digest.
