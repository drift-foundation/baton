# Installing a Baton release

A release archive cut after 04T carries the frozen runtime, the worker image
build inputs and this guide. Its installed command builds the worker images on
your machine and records what each worker needs. Releases cut before 04T
(12.0.0-rc.1 and 12.0.0-rc.2) are runtime-only: they carry no `worker-context/`,
so `pool install-images` refuses there and their images must be built from a
checkout. Two further limits are stated plainly:

- The **clean-install gate** (a fresh container that installs the archive and
  completes one Job) is not yet part of `just release`. Its plan and runner
  contract exist (`python/tools/clean_install_gate.py`), tested only with a
  simulated runner. A release is certified by its full `just test-all`, not by a
  real end-to-end installation.
- `pool compose-worker` still needs the image fields named explicitly;
  `pool add-worker` (Job 04S, below) reads them from the record as defaults.

## Prerequisites

Use Linux x86-64, a Docker daemon accessible to the installing account, Git for
your project's repositories, tar, and Python 3 (one JSON read in the first-Run
commands below). The frozen runtime itself needs no host Python environment, pip
or Baton checkout. Allow disk space for two worker
images, their build cache and each instance's workspaces. Image builds need
network access for the recipes' base image, apt and npm inputs. The Python
wheels are shipped inside the archive and pinned by hash; this does not pin the
upstream base/apt/npm supply chain or promise identical image IDs across machines.

Select an existing nonzero **workspace group** the account can use; configure its
numeric gid in the worker pool. There is no required gid 1001. Provision writable,
disk-backed instance/workspace roots outside the unpacked release and project
checkout. Select a private **broker root** for credential sources. Instances using
the same provider account must use the same broker root and one refresher; use
private credential files owned by the installing account. Never copy another
machine's credentials into the release. After bootstrap, log each account into
the broker and register it with the instance using
`baton-v12-stack account add <claude-|codex-account> --instance <instance.json> --request-id <new-uuid>`,
then `baton-v12-stack account check --instance <instance.json>` (Job 04S; see
[Broker accounts](docs/BROKER-ACCOUNTS.md)); the registry is written for you.

Prepare your operator-selected `inputs.json` (`baton.v12.stack-bootstrap/1`):
owner/receipt participants, retention and integration policy, worker pool and
workspace group, credential-source registry with `broker_root`, and provider
settings. These are installation selections, not release test fixtures. Use the
bootstrap and pool help in the shipped executable for the supported options and
[the stack reference](docs/STACK.md#just-bootstrap--the-deployment-itself) for the
input schema. An empty pool installs an idle instance but cannot run a Job.

## What a release ships

`~/opt/baton/releases/<version>/` holds the archive, `MANIFEST.json`,
`evidence.json` and `SHA256SUMS`. The archive unpacks to:

```
INSTALL.md                       this guide, from the released commit
distro/                          the frozen runtime and its one executable
distro/_internal/                its interpreter and pinned libraries (no host Python)
distro/release.json              the release label `identity` reports
distro/worker-images.json        the images the release's own build produced
worker-context/CONTEXT.json      pins every file below by SHA-256
worker-context/worker/Dockerfile.claude, worker/Dockerfile.codex, ...
worker-context/wheels/           the locked Python wheels, used offline
```

`MANIFEST.json` names the `CONTEXT.json` digest (`worker_context`) and each
provider's image record (`worker_images`); `distro/worker-images.json` is bound
by the runtime digest. Image IDs in the release's record are the release
machine's build results. On another machine, use the record your own
installation writes (below).

## Unpack and install the worker images

Verify the release's published SHA256SUMS before unpacking. Replace `<version>`
with a release cut after 04T (one whose archive lists `worker-context/`). Set the
absolute paths for your release, image state, instance, input document and
**your project** repository (the project need not be Baton):

```sh
sha256sum -c SHA256SUMS
release_dir=/srv/baton-release
image_state=/srv/baton-images
instance_dir=/srv/baton-instance
inputs_file=/srv/baton-config/inputs.json
project_repo=/srv/my-project
mkdir -p "$release_dir"
tar -xzf "baton-<version>-linux-x86_64.tar.gz" -C "$release_dir"
baton="$release_dir/distro/baton-v12-stack"
"$baton" pool install-images --request-id "$(uuidgen)" --state "$image_state"
```

Run `pool install-images` from the **unpacked release** as above, not from an
instance's runtime: its default `--context` is the `worker-context/` beside the
running `distro/`, and an instance's copied runtime has none beside it (it then
refuses, naming `--context <release>/worker-context`). It verifies
`worker-context/` against `CONTEXT.json`, refuses
a context other than the one this runtime was released with, and builds each
provider recipe once with `docker build` (logs in `$image_state/<provider>.log`).
It writes and prints `$image_state/worker-images.json`
(`baton.v12.worker-images/1`):

```
{"schema": "baton.v12.worker-images/1", "context_sha256": "<CONTEXT.json sha256>",
 "providers": {"claude": {"reference": "baton-v12-worker:claude-<16 hex>",
                          "digest": "sha256:<image ID>",
                          "cli_build": "<the Claude Code version the recipe pins>",
                          "marker": {<the verifier-layout marker document>}},
               "codex":  {...}},
 "requests": {"<request id>": {"context": "<the worker-context directory>"}}}
```

A failed build names its provider, log and the exact command to rerun; providers
already built are kept. Rerunning with the same state replays the record without
rebuilding. The same `--request-id` with another `--context` refuses. Keep the
state and its Docker images together; if images were deliberately removed, use a
new, empty state directory to rebuild. A replay does not claim the daemon still
retains an image. `--context DIR` names another unpacked `worker-context/`; the
default is the one beside the runtime you run.

`pool add-worker --images "$image_state"` (below) reads each provider's
`reference`, `digest`, `cli_build` and `marker` from this record, so none of
them is typed. Only the expert `pool compose-worker` takes them explicitly
(`--image-reference`, `--image-digest`, `--cli-build`, and the marker file
`"$release_dir/worker-context/worker/verifier-layout-marker.json"` as
`--verifier-layout`).

## Bootstrap, register the project and create the first Run

These are the installed command spellings of this release. `job create` takes
the instance directory; lifecycle and catalog take the `instance.json` selector.
No `just`, source tree or prepared venv is used. Install with an empty pool:
`"$baton" instance bootstrap --example-inputs > "$inputs_file"` writes the
minimal document. Bootstrap records the project's HEAD commit as the revision
new Jobs start from and prints it (`base`); name `line_declared_base` and
`canonical_target_id` in the inputs to choose another. Bootstrap clones the project into the instance; it does not
create a Job or silently choose provider credentials. Workers are added after
installation (below), with defaults from the image record above.

```sh
"$baton" instance bootstrap \
  --inputs "$inputs_file" --destination "$instance_dir" \
  --distro "$release_dir/distro" --repository-source "$project_repo" --channel release
baton="$instance_dir/distro/baton-v12-stack"
selector="$instance_dir/instance.json"
"$baton" status --instance "$selector"
```

Register a provider account (it runs `claude auth login` or
`codex login --device-auth` only when the broker needs it), then add one
implementation and one review worker. The first worker names the image state,
the worker network, the workspace group and the default verification command;
later workers inherit them. Each worker is applied on its own by the bootstrap
repeat; no role or number of workers is required per account. `pool check`
then says whether the pool is ready to schedule (for example, "no review
worker: Runs cannot complete review"):

```sh
"$baton" account add claude-team --instance "$selector" --request-id "$(uuidgen)"
"$baton" pool add-worker claude-team-impl --instance "$selector" --request-id "$(uuidgen)" \
  --role implementation --account claude-team --images "$image_state" \
  --network <worker network> --workspace-group <workspace group> --verification 'sh tests/verify.sh'
"$baton" pool add-worker claude-team-review --instance "$selector" --request-id "$(uuidgen)" \
  --role review --account claude-team
"$baton" pool check --instance "$selector"
```

A Codex worker also names `--model` and `--reported-identity`. Each refusal
names its fix; a serving instance refuses with `instance stop`.

Select and retain fresh UUIDv4 values for `team_id` and `project_id`. Set
`source_dir` to the exact implementation worker `nominated_source` from the
installed `deployment.json` (normally `repo/source-<worker_id>`), not the original
project path. Register with stable request IDs so a retry is the same request:

```sh
"$baton" catalog register-team --instance "$selector" \
  --team "$team_id" --name 'My team' --request-id first-team
"$baton" catalog register-project --instance "$selector" \
  --project "$project_id" --team "$team_id" --name 'My project' \
  --source "$source_dir" --request-id first-project
"$baton" instance start --instance "$selector"
authority_uuid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["authority_uuid"])' "$selector")
"$baton" job create --schedule --instance "$instance_dir" \
  --store "$instance_dir/db/jobs.sqlite3" --incarnation first-run-client \
  --authority-uuid "$authority_uuid" \
  --authority "$instance_dir/db/authority.sqlite3" \
  --control "$instance_dir/db/control.sqlite3" \
  --project "$project_id" --source installed \
  --template baton.v12.job-template.implementation-review/3 \
  --task 'First change' --statement 'Make the agreed first change in this project.' \
  --acceptance 'The agreed behavior is implemented and verified.' \
  --work-scope src --test-scope tests \
  --verification 'sh tests/verify.sh' \
  --request-file /srv/baton-config/first-run-request.json
"$baton" status --instance "$selector"
"$baton" tui --instance "$selector"
```

Replace the statement, acceptance, scopes and verification command with your
project's actual task and runnable check before submission. Retain the creation
reply's Job and Run IDs; `job status J --instance "$selector"` reads that Job.
A successful submission is not completion or acceptance; the TUI shows execution,
review and any required owner action. Repeat the original request file/operands
if the creation reply is lost.

## Release qualification and tester-only inputs

The clean-install gate's injected runner must create a fresh container and private
Docker daemon, transfer only the archive bytes (no bind mounts), unpack, run
`pool install-images`, bootstrap a deterministic fake provider, complete one Job,
and read status and TUI. It must clean up its own container and fail on any failed
step. Today only its plan is tested, with a simulated runner; it does **not**
prove a real end-to-end install, and `just release` does not run it. The packaged
test `tests.tools.test_packaged_worker_images` installs from a release-shaped
tarball with the real frozen command and a **simulated** engine; it proves the
command and the record, not a Docker build.

`baton-w32577-reference:20260913`, the private-line image
`baton-w71917-provider-gate:20260905`, and workspace gid **1001** are test-host
setup, **never installation prerequisites**. Engine tests separately select their
image digests and local group through the variables documented in
[TESTING.md](python/TESTING.md). Do not copy those selections into user inputs,
image installation or this clean-install gate.
