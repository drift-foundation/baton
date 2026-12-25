# Building and releasing Baton v12 (developers)

This page is for Baton developers working in a checkout of the Baton source.
Teams using a release never need it: a release archive carries its own
`INSTALL.md` and `docs/`. The operator README is [../README.md](../README.md).

## From source

Python ≥ 3.13, `just`, Git and Docker. `just build <sha>` builds a commit of this
checkout in a disposable clone, writes its `worker-context/` (fetching the locked
Python wheels, so it needs network access) and builds both worker images from it
(`worker/Dockerfile.claude`, `worker/Dockerfile.codex`), and runs no tests:

```sh
cd v12
just setup                                            # the prepared Python environment
sha=$(git rev-parse HEAD)                             # a committed commit of this checkout
just build "$sha"                                     # runtime + worker images into staged/snapshots/
just bootstrap /abs/inputs.json "<project>" /abs/staged-build/distro
```

The second operand is your project's name, and the installation goes to the project's own directory,
`~/baton-instances/<project>/instance`: a real directory with no timestamp in its name and no link
selecting it. The destination of an installation is the folder the project's directory is placed in
(`BATON_INSTANCES_ROOT`, else `~/baton-instances`, or `--destination <folder>` in the fourth operand),
and the instance is always `<destination>/<project>/instance`: nothing replaces the project's placement
(owner ruling 2026-12-17). The instance keeps that path, and every later build or release is deployed
into it ([Stack guide](STACK.md#name-the-installation-by-its-project)).

The release root is `BATON_RELEASE_ROOT` (default `~/opt/baton`); `just build`
prints the staged build's directory. Then continue at step 4 of the [operator README](../README.md#getting-started). Plain `just build`
(no commit) builds only the runtime, into `python/build/out/distro`, without worker
images. Cutting a certified release (`just release VERSION`) runs the full suite,
which needs the engine test images named in [python/TESTING.md](../python/TESTING.md).
Building those images is not documented yet; that is a known gap.


## Installation and releases

> **Status.** The release channel below is the agreed target (owner, 2026-12-15), built as Job 04A.
> `just build <sha>`, `just release <version>`, `just deploy`, `just releases` and `just channel`
> exist (`python/tools/release.py`), and `identity` reports `release`: the version, `staged <id>` or
> `dev build`. The first releases were runtime-only tarballs with no worker images or image
> installer ([Release history](#release-history)). A release cut after 04T also carries
> `worker-context/` (the worker image build inputs) and [INSTALL.md](../INSTALL.md); its
> `baton-v12-stack pool install-images --request-id <uuid> --state <dir>`, run from the unpacked
> release, builds the worker images and writes `<dir>/worker-images.json` (per provider: `reference`,
> `digest`, `cli_build`, `marker`). Before it stops anything, `just deploy` asks the target's own
> provider policy (from its `worker-context/`) which adapter it realizes for each installed provider
> worker, and (0AD) compares each worker image's Baton files with that `worker-context/`; when any adapter
> differs from the stored one or any image carries other worker code, the target runtime builds its worker images (`pool
> install-images`, kept under `<release root>/worker-images/`) and deploy passes `upgrade-runtime
> --worker-images` the plan moving every provider worker to them at its same CLI build ([Stack
> guide](STACK.md)). A target without `worker-context/` (a commit from before 04T) is refused
> for an instance with provider workers, naming the commands to do it by hand. A release that needs a store conversion
> is not deployed in place: deploy refuses before stopping anything, and the path across it is `job export` and `job load` (Job 06C; owner ruling 2026-12-17). The clean-install gate (a fresh container installing the archive and completing one Job)
> is not yet part of `just release`.

### What a release is

A Baton build is a self-contained frozen bundle: `distro/baton-v12-stack` (an x86-64 executable)
plus `distro/_internal/` (its own Python interpreter and every pinned dependency). It needs no
system Python, virtualenv or pip on the target.

A **release** is one such build, certified and stored read-only under a version:

```
~/opt/baton/staged/snapshots/<ts>-baton-<sha8>/      every build; dev instances may deploy these
    distro/  worker-context/  INSTALL.md  docs/  BUILD.json  build.log  SHA256SUMS
~/opt/baton/releases/<version>/                      certified, read-only
    baton-<version>-linux-x86_64.tar.gz              distro/ (with worker-images.json), worker-context/,
                                                     INSTALL.md, docs/; sorted entries, fixed mtimes
                                                     (releases before 04T: distro/ only)
    MANIFEST.json                                    version, commit, tree, certifying evidence,
                                                     broker contract version, store schema versions,
                                                     worker images and the worker-context digest
    evidence.json                                    the certifying test-all evidence (below)
    SHA256SUMS
~/opt/baton/releases/current -> <version>            the highest certified version
```

Versions look like `12.<release>.<patch>`, with no release-candidate suffix.
A release is cut only from a clean, committed `main` HEAD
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
`just channel <project> dev|release`); a selector without the member is read as `dev`:

- `dev` — may deploy any staged build (the Baton development instance).
- `release` — accepts certified releases only, and upgrades only when its operators choose.

Deploying to one instance never stops, restarts or upgrades another.

### Recipes (Job 04A)

| Recipe | Does |
| --- | --- |
| `just build <sha>` | Builds the exact commit into `staged/`. |
| `just release <version> [--retest]` | Refuses unless `main` is clean and committed; runs (or reuses) a green full `just test-all` of that tree, builds it, writes `releases/<version>/` read-only with manifest and checksums, and prints the `git tag` command for the owner to run. |
| `just deploy <project> <version\|staged-id>` | Upgrades the instance in place, the only upgrade path: verifies the checksum, refuses while anything is executing, then stop → `upgrade-runtime` → start, and checks `identity` against the manifest. Take the snapshot first (below). When the target realizes a different worker adapter, or a worker image carries other worker code than the target's `worker-context/` (0AD), it first builds the target's worker images and passes `upgrade-runtime` the `--worker-images` plan. Refuses a staged build on a `release` instance, and refuses a version older than the stores' schema (naming the converter). |
| `just releases` | Lists versions, which instance runs which, and compatibility. |
| `just batch-evidence <log> <checkout>` | Debug: records a `just test-all` run as evidence for the tree it tested. |
| `just channel <project> dev\|release` | Records an instance's channel. |
| `just instance <project>` | Checks the project name as every recipe does and prints the instance's real directory. Changes nothing. |

The release root is `BATON_RELEASE_ROOT` (default `~/opt/baton`); a relative one is read once, as the
directory it names where you typed the command, and nothing but your shell expands a `~`. Instances are looked up by
project name under `BATON_INSTANCES_ROOT` (default `~/baton-instances`). An installation kept at an
older timestamp directory is named by the `<project>` link beside it, and `just releases` lists it
by project with the directory it is kept at. A recipe takes the project name and nothing else:
never a path, and never a directory of the checkout (owner ruling 2026-12-17). `just promote` and
the `current` link are retired: no recipe follows `current`, and the one link a recipe follows is a
project's link to a timestamp directory beside it
([Stack guide](STACK.md#name-the-installation-by-its-project)). A refusal says what is wrong (a word
that is no project name is an `invalid project name`, with why) and prints the recipe's fixed form
with its words to fill in, by absolute path, so it runs from the repository root; nothing you typed
is put back into a printed command, and nothing renames an installation. `just releases` reports a
retired link that is still there. `BATON_INSTANCES_ROOT` must be absolute as typed. Every path you
type is resolved once, where you typed it, to its full path, which every later step then uses;
nothing expands a `~` (unquoted it was your shell's, quoted it is a directory called `~`).

An upgrade is a check of the name, a snapshot, then the deploy, in place
([Stack guide](STACK.md#upgrade-in-place-just-deploy)):

```sh
PROJECT=acme VERSION='12.<release>.<patch>'     # your project's name; the version to deploy
INSTANCE=$(just instance "$PROJECT") &&
"$INSTANCE/distro/baton-v12-stack" snapshot --instance "$INSTANCE/instance.json" \
  --output "$(dirname "$INSTANCE")/snapshots/$(date -u +%F)-pre-$VERSION" &&
just deploy "$PROJECT" "$VERSION"
```

The check comes first: `just instance` validates the instances root and the project name as
`just deploy` does and prints the instance's real path, so a name or root that would be refused is
refused before the snapshot, and the `&&` chain stops before the deploy when the snapshot fails.
Both recipes read `BATON_INSTANCES_ROOT` from the environment; set it once with
`export BATON_INSTANCES_ROOT=/absolute/path` when your instances are not under `~/baton-instances`.

Rollback is `just deploy <project> <older-version>`, within the store-schema limit above. Past that
limit the way back is the snapshot taken before the deploy; no command restores one yet, so the
[Stack guide](STACK.md#upgrade-in-place-just-deploy) says what a restore by hand must cover.


## Release qualification and tester-only inputs

The clean-install gate's plan and runner contract exist
(`python/tools/clean_install_gate.py`), tested only with a simulated runner; a
release is certified by its full `just test-all`, not by a real end-to-end
installation. The gate's injected runner must create a fresh container and private
Docker daemon, transfer only the archive bytes (no bind mounts), unpack, run
`pool install-images`, bootstrap a deterministic fake provider, complete one Job,
and read status and TUI. It must clean up its own container and fail on any failed
step. `just release` does not run it. The packaged test
`tests.tools.test_packaged_worker_images` installs from a release-shaped tarball
with the real frozen command and a **simulated** engine; it proves the command and
the record, not a Docker build.

`baton-w32577-reference:20260913`, the private-line image
`baton-w71917-provider-gate:20260905`, and workspace gid **1001** are test-host
setup, **never installation prerequisites**. Engine tests separately select their
image digests and local group through the variables documented in
[TESTING.md](../python/TESTING.md). Do not copy those selections into user inputs,
image installation or the clean-install gate.

## The documentation a release ships (Job 04Z)

A release must be self-contained: a team using it never needs, or is pointed at,
this source tree. `SHIPPED_DOCS` in `python/tools/release.py` lists each shipped
page and its place in the archive (`INSTALL.md` at the top, the rest under
`docs/`); `just build` copies the commit's own pages there and rewrites their
relative links to the archive's layout. `just release` refuses, naming the page,
line and link or phrase, when a shipped page links anything outside the archive
or mentions a host path (`/home/`, `~/src`), a clone or checkout of Baton, a path
into this source tree, or a source-only recipe. Keep shipped pages to what a
release user needs; developer pages (this one, `STACK.md`, `DESIGN.md`,
`python/DEPLOYMENT.md`, `python/TESTING.md`) are not shipped and are not linked
from shipped pages. `docs/V12-WORKER-INSTRUCTIONS.md` ships byte for byte: it is
the instruction text every worker's adapter embeds, so its mentions of Baton's own
development apply only when the project is Baton; its links are still checked.

<!-- version-history: begin -->
## Release history

This section is a record, not a procedure: it keeps the concrete versions it names.

- `12.0.0-rc.1` and `12.0.0-rc.2`: runtime-only tarballs (`distro/` only), with no worker images
  or image installer.
<!-- version-history: end -->
