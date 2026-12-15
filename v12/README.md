# Baton v12

Baton schedules engineering work across a pool of workers and records each Job’s progress from nomination through review and integration.

- [Effective Baton](docs/EFFECTIVE-BATON.md) — start here: how owners and copilots work with Baton.
- [Using Baton effectively](docs/effective_baton/README.md) — how-to index for operators.
- [Stack guide](docs/STACK.md) — install and operate an instance.
- [System design](docs/DESIGN.md) — the specification for v12 behavior.

## Getting started

From nothing to a first reviewed Job. Releases `12.0.0-rc.1` and `12.0.0-rc.2`
were cut runtime-only: their tarballs carry `distro/` but no worker images or image
installer, so with them start from source ([From source](#from-source)) for steps 2
and 3. A release cut after 04T also carries `worker-context/` (the worker image build
inputs) and `INSTALL.md`, and its `baton-v12-stack pool install-images` builds the
worker images on your machine ([INSTALL.md](INSTALL.md#unpack-and-install-the-worker-images)).
Below, `baton-v12-stack` is the installed `<instance>/distro/baton-v12-stack`, `I`
is the instance's `instance.json`, and `J`/`R` are a Job's display ID and a Run's
UUID. Each step links the page with the full procedure.

1. **Prerequisites.** Linux x86-64; a Docker daemon the installing account can use
   (for example through the `docker` group); Python ≥ 3.13, `just`, Git and tar;
   disk for two worker images and each instance's workspaces; a nonzero workspace
   group. See [INSTALL.md](INSTALL.md#prerequisites).
2. **Build the runtime and worker images.** `just build <sha>` (see
   [From source](#from-source)) builds that commit's runtime and both worker images
   into the release root's `staged/snapshots/<ts>-baton-<sha8>/`. Its
   `distro/worker-images.json` records each provider under
   `providers.<provider>`, and its `BUILD.json` records the same entries under
   `worker_images.<provider>`: `reference` is the `--image-reference`,
   `digest` (`sha256:…`) the `--image-digest` and `cli_build` the `--cli-build` for
   step 5. A release cut after 04T instead sits in `releases/<version>/` with
   `MANIFEST.json` and `SHA256SUMS` beside its tarball (`sha256sum -c SHA256SUMS`
   there verifies it); from the unpacked tarball,
   `baton-v12-stack pool install-images --request-id <uuid> --state /abs/image-state`
   builds the images and writes the same fields for this machine to
   `/abs/image-state/worker-images.json`. Use that record's digests: image IDs are
   local build results. rc.1 and rc.2 hold only `distro/`.
3. **Bootstrap the instance** from that staged runtime:
   `just bootstrap /abs/inputs.json /abs/instance <staged build>/distro`, or with that
   build's own `distro/baton-v12-stack`,
   `baton-v12-stack instance bootstrap --inputs inputs.json --destination /abs/instance --distro /abs/staged/distro --repository-source /abs/project`.
   Bootstrap clones your project repository into the instance. Start with an empty
   pool (`baton-v12-stack instance bootstrap --example-inputs` prints the minimal
   inputs document; bootstrap records your repository's HEAD as the commit new Jobs
   start from and prints it, unless the inputs name `line_declared_base`); workers are
   added to the installed instance in step 5.
   See [Stack guide](docs/STACK.md#just-bootstrap--the-deployment-itself).
4. **Provider accounts** (installed `account` commands, Job 04S; they need a runtime
   that includes 04S, which `12.0.0-rc.1` and `12.0.0-rc.2` do not). Each account lives in
   the broker root as a directory named `claude-<account>` or `codex-<account>`.
   `baton-v12-stack account add claude-acme --instance I --request-id <new-uuid>` runs
   `claude auth login` (or `codex login --device-auth` for a `codex-*` account) in a
   private staging directory only when the broker lacks the account or it needs login,
   installs the result in the broker, and registers it in the instance's credential-source
   registry (`config/credential-sources.json`, 0600, with `broker_root`; never edit it by
   hand). Check every registered account with
   `baton-v12-stack account check --instance I`; a nonzero exit names each fix.
   `account list`, `account login`, `account refresh` and `account remove` complete the set.
   See [Broker accounts](docs/BROKER-ACCOUNTS.md).
5. **Workers** (Job 04S). Name each worker `<provider>-<account>-<role>`
   (`claude-acme-impl`, `claude-acme-review`); an account may serve any number and
   roles of workers, and the pool needs an implementer and a reviewer somewhere. With the
   instance stopped,
   `baton-v12-stack pool add-worker claude-acme-impl --instance I --request-id <new-uuid> --role implementation --account claude-acme --images /abs/image-state --network <worker network> --workspace-group <group> --verification 'sh tests/verify.sh'`
   composes the worker from this release's defaults: image reference, digest, CLI build
   and verifier-layout marker from step 2's `/abs/image-state/worker-images.json`, the
   account's registry and credential slot, participant `worker.<worker-id>`, and an
   instance-owned task document and record. The first worker names the image state,
   network, workspace group and default verification; later workers inherit them, so
   `baton-v12-stack pool add-worker claude-acme-review --instance I --request-id <new-uuid> --role review --account claude-acme`
   adds the reviewer (a Codex worker also names `--model` and `--reported-identity`).
   Each worker is installed on its own by the bootstrap repeat, whatever its role; a pool
   may, for example, use one account only for implementation. Check the pool with
   `baton-v12-stack pool check --instance I`, and remove a worker with
   `baton-v12-stack pool remove-worker W --instance I --request-id <new-uuid>`.
   The expert `pool compose-worker` (`--help` lists its operands) still composes a
   document by hand; name `--credential-sources <instance>/config/credential-sources.json`
   there, so every worker shares the one registry `account add` writes, and add the
   document with `pool add-worker W --instance I --request-id <new-uuid> --worker /abs/W.json`.
   See [Add or remove a subscription](docs/STACK.md#add-or-remove-a-subscription-worker).
6. **Register the project.** `baton-v12-stack catalog register-team --instance I --team T --name 'My team' --request-id first-team`,
   then `catalog register-project` with the implementation worker's source;
   `baton-v12-stack instance repository --instance I` shows the instance's repositories.
   See [INSTALL.md](INSTALL.md#bootstrap-register-the-project-and-create-the-first-run).
7. **Start and watch.** `baton-v12-stack instance start --instance I`, then
   `baton-v12-stack tui --instance I` (or `baton-v12-stack monitor --instance I`).
8. **First Job.** Create it with `job create --schedule` as shown in
   [INSTALL.md](INSTALL.md#bootstrap-register-the-project-and-create-the-first-run):
   today creating a Job also schedules its first Run; Job 015 makes `job create`
   park the Job until `job schedule J` schedules it.
   Follow it with `baton-v12-stack job status J --instance I` and the TUI. The
   TUI's Job headline carries the review verdict: READY FOR INTEGRATION (or
   `ALL PHASES COMPLETE · REVIEW ACCEPTED`) once review accepts the candidate
   ([Job viewer](python/JOB-VIEWER.md#planned-phases-and-admitted-attempts)). Then record the
   integration and archive the Job
   ([Finish and archive](docs/effective_baton/finish-and-archive.md)).
9. **Ways of working.** [Effective Baton](docs/EFFECTIVE-BATON.md) covers handoffs,
   rulings, review rounds and evidence, and ends with a section for your AGENTS.md.

### From source

Python ≥ 3.13, `just`, Git and Docker. `just build <sha>` builds a commit of this
checkout in a disposable clone, writes its `worker-context/` (fetching the locked
Python wheels, so it needs network access) and builds both worker images from it
(`worker/Dockerfile.claude`, `worker/Dockerfile.codex`), and runs no tests:

```sh
cd v12
just setup                                            # the prepared Python environment
sha=$(git rev-parse HEAD)                             # a committed commit of this checkout
just build "$sha"                                     # runtime + worker images into staged/snapshots/
just bootstrap /abs/inputs.json /abs/instance /abs/staged-build/distro
```

The release root is `BATON_RELEASE_ROOT` (default `~/opt/baton`); `just build`
prints the staged build's directory. Then continue at step 4. Plain `just build`
(no commit) builds only the runtime, into `python/build/out/distro`, without worker
images. Cutting a certified release (`just release VERSION`) runs the full suite,
which needs the engine test images named in [python/TESTING.md](python/TESTING.md).
Building those images is not documented yet; that is a known gap.

## Installation and releases

> **Status.** The release channel below is the agreed target (owner, 2026-12-15), built as Job 04A.
> `just build <sha>`, `just release <version>`, `just deploy`, `just releases` and `just channel`
> exist (`python/tools/release.py`), and `identity` reports `release`: the version, `staged <id>` or
> `dev build`. Releases `12.0.0-rc.1` and `12.0.0-rc.2` have been cut; both are runtime-only
> tarballs with no worker images or image installer. A release cut after 04T also carries
> `worker-context/` (the worker image build inputs) and [INSTALL.md](INSTALL.md); its
> `baton-v12-stack pool install-images --request-id <uuid> --state <dir>`, run from the unpacked
> release, builds the worker images and writes `<dir>/worker-images.json` (per provider: `reference`,
> `digest`, `cli_build`, `marker`). Before it stops anything, `just deploy` asks the target's own
> provider policy (from its `worker-context/`) which adapter it realizes for each installed provider
> worker; when any differs from the stored one, the target runtime builds its worker images (`pool
> install-images`, kept under `<release root>/worker-images/`) and deploy passes `upgrade-runtime
> --worker-images` the plan moving every provider worker to them at its same CLI build ([Stack
> guide](docs/STACK.md)). A target without `worker-context/` (a commit from before 04T) is refused
> for an instance with provider workers, naming the commands to do it by hand. A store conversion
> is still the new runtime's `upgrade` (deploy refuses and prints that command). The clean-install gate (a fresh container installing the archive and completing one Job)
> is not yet part of `just release`.

### What a release is

A Baton build is a self-contained frozen bundle: `distro/baton-v12-stack` (an x86-64 executable)
plus `distro/_internal/` (its own Python interpreter and every pinned dependency). It needs no
system Python, virtualenv or pip on the target.

A **release** is one such build, certified and stored read-only under a version:

```
~/opt/baton/staged/snapshots/<ts>-baton-<sha8>/      every build; dev instances may deploy these
    distro/  worker-context/  INSTALL.md  BUILD.json  build.log  SHA256SUMS
~/opt/baton/releases/<version>/                      certified, read-only
    baton-<version>-linux-x86_64.tar.gz              distro/ (with worker-images.json), worker-context/,
                                                     INSTALL.md; sorted entries, fixed mtimes
                                                     (rc.1 and rc.2: distro/ only)
    MANIFEST.json                                    version, commit, tree, certifying evidence,
                                                     broker contract version, store schema versions,
                                                     worker images and the worker-context digest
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
3. Builds the commit into `staged/` (its worker-context and, unless `--no-images`, its worker
   images, through the one build owner `tools/worker_image_install.py`; a commit from before 04T
   is refused by name), or reuses a clean staged build of it, then packages and checksums it into
   `releases/<version>/` read-only.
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
| `just deploy <instance> <version\|staged-id>` | Verifies the checksum, refuses while anything is executing, then stop → `upgrade-runtime` → start, and checks `identity` against the manifest. When the target realizes a different worker adapter, it first builds the target's worker images and passes `upgrade-runtime` the `--worker-images` plan. Refuses a staged build on a `release` instance, and refuses a version older than the stores' schema (naming the converter). |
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

1. Unpack a release and run its bundle's `baton-v12-stack instance bootstrap --inputs <inputs.json>
   --destination ~/baton-instances/<team>-<ts> --channel release --repository-source <team repository>`
   (an installed bundle installs itself when `--distro` is omitted, and refuses without
   `--repository-source` or `--no-repositories`), with a worker pool capped so both instances'
   combined load fits the provider accounts.
2. Register the team and project in that instance's catalog, register each shared account with
   `baton-v12-stack account add <account> --instance <instance.json> --request-id <new-uuid>`
   (it registers the existing login without logging in again), and run
   `baton-v12-stack account check --instance <instance.json>`; it must list the same broker accounts.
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
instance's credential-source registry names the root as `broker_root`, `account check` prints
it, and a second copy of an account's login in a known instance location is refused with its path
and fix ([runbook: adding a second instance on this box](docs/BROKER-ACCOUNTS.md#adding-a-second-instance-on-this-box)).

**Kept separate per instance:** stores, state, logs, worker container names and networks,
workspace and scratch roots. Worker images are shared by digest.
