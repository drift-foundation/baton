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
just bootstrap /abs/inputs.json /abs/instance /abs/staged-build/distro
```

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
> `dev build`. Releases `12.0.0-rc.1` and `12.0.0-rc.2` have been cut; both are runtime-only
> tarballs with no worker images or image installer. A release cut after 04T also carries
> `worker-context/` (the worker image build inputs) and [INSTALL.md](../INSTALL.md); its
> `baton-v12-stack pool install-images --request-id <uuid> --state <dir>`, run from the unpacked
> release, builds the worker images and writes `<dir>/worker-images.json` (per provider: `reference`,
> `digest`, `cli_build`, `marker`). Before it stops anything, `just deploy` asks the target's own
> provider policy (from its `worker-context/`) which adapter it realizes for each installed provider
> worker; when any differs from the stored one, the target runtime builds its worker images (`pool
> install-images`, kept under `<release root>/worker-images/`) and deploy passes `upgrade-runtime
> --worker-images` the plan moving every provider worker to them at its same CLI build ([Stack
> guide](STACK.md)). A target without `worker-context/` (a commit from before 04T) is refused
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
    distro/  worker-context/  INSTALL.md  docs/  BUILD.json  build.log  SHA256SUMS
~/opt/baton/releases/<version>/                      certified, read-only
    baton-<version>-linux-x86_64.tar.gz              distro/ (with worker-images.json), worker-context/,
                                                     INSTALL.md, docs/; sorted entries, fixed mtimes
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
