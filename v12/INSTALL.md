# Installing a Baton release

This guide takes a new Linux machine, with nothing Baton-related on it, to an
installed instance running its first Run. Everything it uses ships in the
release archive: the frozen runtime (`distro/`), the worker image build inputs
(`worker-context/`), this guide and the documentation in `docs/`. No Baton
source checkout, development environment or `just` is needed.

The one thing you may already have is a **credential broker** in
`~/.config/baton/broker`, holding provider accounts another Baton instance on
this machine uses. Both cases are covered under
[Provider accounts and the broker](#provider-accounts-and-the-broker): with no
broker, you create it; with one, you reuse it and never recreate or copy it.

## Documentation in this release

All of it is in this archive, beside this guide:

- [Effective Baton](docs/EFFECTIVE-BATON.md): the copilot and owner guide. Start
  here once the instance runs: how owners and copilots work with Baton, with a
  section to paste into your project's `AGENTS.md`.
- [Using Baton effectively](docs/effective_baton/README.md): step-by-step pages
  for common operator tasks.
- [Operator README](README.md): the installation steps at a glance, and a
  second instance on the same machine.
- [Broker accounts](docs/BROKER-ACCOUNTS.md): provider accounts, the broker root,
  its contract and the custody guard.
- [Worker instructions](../docs/V12-WORKER-INSTRUCTIONS.md): the instructions every
  worker receives with its Run, exactly as delivered.

Every command also answers `--help` with its exact operands.

## Prerequisites

Check each item, and install what is missing. The commands shown are for
Debian or Ubuntu; use your distribution's equivalents elsewhere.

- **Linux on x86-64.** Check: `uname -m` prints `x86_64`.
- **Docker, usable without sudo.** The worker images are built and run with
  Docker. Check: `docker info` succeeds as your own user. If `docker` is
  missing, install Docker Engine (`sudo apt install docker.io`, or Docker's own
  packages). If `docker info` says permission denied, add yourself to the
  `docker` group, `sudo usermod -aG docker "$USER"`, then log out and in again;
  `id -nG | grep -qw docker && echo ok` checks it.
- **Shell tools:** `tar`, `sha256sum`, `uuidgen`, `git` and `python3` (one JSON
  read in the first-Run commands). Check: `command -v tar sha256sum uuidgen git python3`
  prints five paths. Install: `sudo apt install tar coreutils uuid-runtime git python3`.
  The frozen runtime brings its own interpreter: it needs no Python environment,
  pip or virtualenv.
- **Provider CLIs, for logging in.** Logging a provider account into the broker
  runs that provider's CLI on this machine: `claude` for a Claude account and
  `codex` for a Codex account. You need only the ones you will log in with, and
  only when a login is required (an existing broker account that is logged in
  needs none). Check: `claude --version`, `codex --version`. Install with Node.js
  and npm (`sudo apt install nodejs npm`, Node.js 18 or newer):
  `npm install -g @anthropic-ai/claude-code` and `npm install -g @openai/codex`
  (with a user-writable npm prefix, or with sudo). The workers use their own
  pinned CLIs inside the worker images, not these.
- **A workspace group.** Workers write their workspaces through a dedicated,
  nonzero group that your account holds and nothing else uses. Create it once:
  `sudo groupadd --system baton-workspace && sudo usermod -aG baton-workspace "$USER"`,
  then log out and in again. Check: `id -nG | grep -qw baton-workspace && echo ok`.
- **A worker network.** Workers reach their provider through a Docker network
  you name. Create a dedicated one once: `docker network create baton-workers`.
  Check: `docker network inspect baton-workers`. (Docker's default `bridge`
  network also gives outbound access; a network that limits egress to the
  providers is better, if your site provides one.)
- **Network access and disk space.** Building the worker images downloads the
  recipes' base image, apt and npm inputs (the Python wheels ship in the archive,
  pinned by hash). Allow disk space for two worker images, their build cache and
  each instance's repositories and workspaces.

## Where state goes

Pick the locations once; the commands below use these variables. All of them are
yours to choose, outside the unpacked release, on disk-backed storage:

| What | Where (as below) | Holds |
| --- | --- | --- |
| Unpacked release | `$HOME/baton/release-<version>` | `distro/`, `worker-context/`, `INSTALL.md`, `docs/`; read-only use |
| Image state | `$HOME/baton/images` | `worker-images.json` and the build logs; the images themselves live in Docker |
| Inputs document | `$HOME/baton/config/inputs.json` | your bootstrap selections |
| Instance | `$HOME/baton-instances/<project>/instance` | `instance.json`, its copy of the runtime, stores (`db/`), configuration (`config/`, including the credential-source registry), logs, the cloned project repositories and the workspaces |
| Broker root | `~/.config/baton/broker` (the default) | one directory per provider account (`claude-<name>`, `codex-<name>`); shared by every instance on this machine |

An instance is named by the project it serves. A project name is lowercase
letters, digits, `.`, `_` and `-`, starts with a letter or a digit, is at most
63 characters, and is not `current`. It is installed straight into
`~/baton-instances/<project>/instance`, a real directory with no date in its
name and no link selecting it, and it keeps that path for its whole life: its
records hold absolute paths, so it is never moved or copied. The destination
you give `instance bootstrap` is the folder (`--destination`, by default
`BATON_INSTANCES_ROOT`, else `~/baton-instances`) and the project's name places
the installation in it (`--project`): the instance is always
`<destination>/<project>/instance`, and the destination is never the instance
directory itself (owner ruling 2026-12-17). This guide gives
no command that upgrades it in place (owner ruling 2026-12-17). A team moves to
a later release by exporting its Jobs and loading them into a fresh
installation of that release (`job export`, then `job load`), and those two
commands are not in this release yet. An installation made earlier under a
timestamp directory name keeps that path too. Give it its project name with a link
beside it: `ln -s -- <timestamp directory name> ~/baton-instances/<project>`.

Keeping instances under `~/baton-instances` lets every instance's account checks
find a stray second copy of an account's login. Provider logins never go
anywhere else, including the CLIs' own `~/.claude` and `~/.codex`.

## What a release ships

A release is published as a directory holding the archive,
`MANIFEST.json`, `evidence.json` and `SHA256SUMS`. The archive unpacks to:

```
INSTALL.md                       this guide
docs/                            the documentation listed above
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
machine's build results. On your machine, use the record your own
installation writes (below).

## Unpack and install the worker images

In the directory holding the release files, verify them, then unpack. Replace
`<version>` with the release's version and `<project>` with your project's
name (the instance is named by the project it serves), and set **your project** repository (the project need not be Baton):

```sh
sha256sum -c SHA256SUMS
release_dir="$HOME/baton/release-<version>"
image_state="$HOME/baton/images"
project="<project>"
instances_dir="$HOME/baton-instances"                 # the destination: the folder instances are placed in
instance_dir="$instances_dir/$project/instance"       # where this one is installed
inputs_file="$HOME/baton/config/inputs.json"
project_repo=/abs/path/to/your-project
mkdir -p "$release_dir" "$(dirname "$inputs_file")"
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

## Bootstrap the instance

These are the installed command spellings of this release. `job create` takes
the instance directory; lifecycle and catalog take the `instance.json` selector.
Install with an empty pool:
`"$baton" instance bootstrap --example-inputs > "$inputs_file"` writes the
minimal document. Edit `owner_participant` and the receipt participants to the
names you want; the other members are installation selections, explained by
`"$baton" instance bootstrap --help`. Bootstrap records the project's HEAD commit
as the revision new Jobs start from and prints it (`base`); name
`line_declared_base` and `canonical_target_id` in the inputs to choose another.
Bootstrap clones the project into the instance; it does not create a Job or
choose provider credentials. Workers are added after installation (below), with
defaults from the image record above.

```sh
"$baton" instance bootstrap \
  --inputs "$inputs_file" --destination "$instances_dir" --project "$project" \
  --distro "$release_dir/distro" --repository-source "$project_repo" --channel release
baton="$instance_dir/distro/baton-v12-stack"
selector="$instance_dir/instance.json"
"$baton" status --instance "$selector"
```

## Provider accounts and the broker

Workers never hold a provider login. Each account's login lives once, in the
broker root (`~/.config/baton/broker` by default), and the broker hands workers
short-lived access tokens only. An instance registers the accounts it uses in
its credential-source registry (`$instance_dir/config/credential-sources.json`);
`account add` writes it, so never edit it by hand. Account names are
`claude-<label>` or `codex-<label>`.

The broker holds provider accounts and their logins only, and it is shared:
instances that share an account share its usage limits and credits, while
models, reasoning levels, workers and cost tiers (the instance's
`config/model-catalog.json` overlay) are set per instance.

First see what exists:

```sh
"$baton" account list --instance "$selector"
```

It prints the broker root it uses, the root's contract, and one line per account
already there: `saved login present`, or `LOGIN REQUIRED (<reason>)` with the exact
`account login` command, and whether it is registered with this instance. The
short-lived access token is refreshed automatically, so its age is not shown. "no accounts under ..." means there is no broker yet.

**(a) No broker yet.** Add each account you will use. `account add` creates the
broker root (0700), runs the provider's login once in a private staging
directory, installs the result in the broker and registers it with this
instance:

```sh
"$baton" account add claude-team --instance "$selector" --request-id "$(uuidgen)"
```

A `claude-*` account runs `claude auth login`; a `codex-*` account runs
`codex login --device-auth`. Complete the login in your browser or terminal as
the CLI asks.

**(b) A broker already exists** in `~/.config/baton/broker` (another instance on
this machine uses it). A second instance on the same machine, run by the same
user, reuses that existing broker: never recreate it, move it or copy it. Do not
create a second root, and do not copy any
`.credentials.json` or `auth.json`. Register each existing account you want with
the same command, naming the account exactly as `account list` printed it:

```sh
"$baton" account add claude-team --instance "$selector" --request-id "$(uuidgen)"
```

For an account that is present and logged in, `account add` only registers it:
it runs no login and changes nothing in the broker. If your broker root is not
the default, name it on the first `account add` with `--broker-root <root>`
(one instance uses one root). Instances sharing a root share its accounts: size
their worker pools together, and never log in to these accounts anywhere else.

**Check, in both cases:**

```sh
"$baton" account check --instance "$selector"
```

It prints the broker root and contract, any second copy of a login it finds
(`CUSTODY`, with its path and fix) and each registered account's saved login;
exit status 1 names every fix.

**An account whose login has lapsed.** An access token that is merely old is
refreshed by the broker when a worker needs it, or now with
`"$baton" account refresh --instance "$selector" --request-id "$(uuidgen)"`. An
account the provider no longer accepts (its refresh was rejected, or a refresh
was interrupted) is reported as `LOGIN REQUIRED` by `account list` and
`account check`, each with the command below. Log it in again in place, which replaces only that account's
login in the broker, for every instance that shares it:

```sh
"$baton" account login claude-team --instance "$selector"
```

Stop the instances that use the account first, or accept that their deliveries
for it refuse until the login completes. See
[Broker accounts](docs/BROKER-ACCOUNTS.md) for the root's layout, contract and
custody guard.

## Add workers

Add one implementation and one review worker. The first worker names the image
state, the worker network, the workspace group and the default verification
command; later workers inherit them. Each worker is applied on its own by the
bootstrap repeat; no role or number of workers is required per account.
`pool check` then says whether the pool is ready to schedule (for example, "no
review worker: Runs cannot complete review"):

```sh
"$baton" pool add-worker claude-team-impl --instance "$selector" --request-id "$(uuidgen)" \
  --role implementation --account claude-team --model claude-sonnet-5-5 --reasoning-level medium --reported-identity claude-sonnet-5-5 \
  --images "$image_state" \
  --network baton-workers --workspace-group baton-workspace --verification 'sh tests/verify.sh'
"$baton" pool add-worker claude-team-review --instance "$selector" --request-id "$(uuidgen)" \
  --role review --account claude-team --model claude-opus-5-5 --reasoning-level medium --reported-identity claude-opus-5-5
"$baton" pool check --instance "$selector"
```

A Codex worker also names `--model` and `--reported-identity`. Every worker, of
either provider, names its level too (`--reasoning-level medium`; owner ruling
2026-12-17): a worker is a `model@level` pair, and with no level Baton records
Astra as medium while the Codex CLI's own bundled default is low. Each refusal
names its fix; a serving instance refuses with `instance stop`.

The model must be in the release's model catalog, which gives its vendor,
family and cost tier. For a model it does not know, write the instance's own
overlay `<instance>/config/model-catalog.json` (never edit `distro/`):

```json
{"schema": "baton.v12.model-catalog/1",
 "models": [{"pattern": "gpt-7-nova*", "vendor": "openai", "family": "nova", "tier": 2, "fitted_for": []}]}
```

This entry is for a Codex worker: `vendor` must be the release's vendor for
the worker's provider (`codex` is `openai`, `claude` is `anthropic`); the
overlay cannot change a vendor and may not carry `providers`. Its entries
override or extend the release catalog by pattern (tier, family, model,
`fitted_for`, new models). Then rerun
`pool add-worker`; for workers already configured, run
`baton-v12-stack pool refresh --instance I` and restart the stack.

## A team's own worker image (toolchain)

The release's worker images carry the provider CLI, Baton's adapter, git and
Debian's `python3`, and nothing project-specific. If your Jobs need a compiler,
language packages or other tools, build your own image ON TOP of the release's
provider image and switch your workers to it (owner ruling 2026-12-18: each
team owns its toolchain). Skip this section if the release's image is enough.

Read the release image's `reference` and `cli_build` for the provider your
workers use from the image record `pool install-images` wrote:

```sh
provider=claude                                  # or codex
base_ref=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["providers"][sys.argv[2]]["reference"])' \
  "$image_state/worker-images.json" "$provider")
cli_build=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["providers"][sys.argv[2]]["cli_build"])' \
  "$image_state/worker-images.json" "$provider")
team_image_dir="$HOME/baton/team-images/$project-$provider"   # one per project: teams sharing this user never overwrite each other's
mkdir -p "$team_image_dir"
```

Write `"$team_image_dir/Dockerfile"`, adding your tools where shown:

```dockerfile
ARG BASE
FROM ${BASE}
USER root
RUN apt-get update \
    && apt-get install --no-install-recommends -y build-essential \
    && rm -rf /var/lib/apt/lists/*
# ... your compiler, packages and other tools ...
USER 65532:65532
LABEL org.opencontainers.image.title="<project>-<provider>" \
      org.opencontainers.image.source="<your repository>"
```

Keep what Baton's layer set up: end as `USER 65532:65532`, leave the
`ENTRYPOINT`, the `ENV` and everything under `/opt/baton` alone, and do not
reinstall or upgrade the provider CLI. `pool upgrade-image` compares the
image's adapter and entrypoint with the release's `worker-context/` and runs the
CLI's version command, so a changed layer is refused. Install everything the
work needs at build time: a Run cannot count on reaching a package index. Label
each tool whose faults you would need to trace (for example its version).

Build the image, record the switch, and switch each of the provider's workers
to it, one `pool upgrade-image` per worker, with the instance stopped
(`"$baton" instance stop --instance "$selector"` if it is serving). The block
runs in a subshell that stops at the first failure, so a failed build or a
refused switch never reaches `pool check`. The next `instance start` runs the
workers on the new image:

```sh
team_tag=1                                      # a new tag for every rebuild
plan="$team_image_dir/switch-$team_tag.plan"    # the switch's operands, recorded once
(
  set -e
  if [ ! -e "$plan" ]; then
    docker build --build-arg BASE="$base_ref" -t "$project-$provider:$team_tag" "$team_image_dir"
    next_image=$(docker image inspect --format '{{.Id}}' "$project-$provider:$team_tag")
    rm -f -- "$plan.new"
    for worker in claude-team-impl claude-team-review; do
      current_image=$(python3 -c 'import json,sys; print(next(w["deployment"]["image_digest"] for w in json.load(open(sys.argv[1]))["workers"] if w["worker_id"] == sys.argv[2]))' \
        "$instance_dir/deployment.json" "$worker")
      printf '%s %s %s %s\n' "$worker" "$current_image" "$next_image" "$cli_build" >> "$plan.new"
    done
    mv -f "$plan.new" "$plan"
  fi
  while read -r worker from_image image build <&3; do
    [ -e "$plan.$worker.done" ] && continue       # switched on an earlier paste
    "$baton" pool upgrade-image --instance "$selector" --worker-id "$worker" \
      --from-image "$from_image" --image "$image" --cli-build "$build" \
      --source "$release_dir/worker-context"
    touch "$plan.$worker.done"
  done 3< "$plan"
  "$baton" pool check --instance "$selector"
)
```

List your own worker names in the loop (`pool check` prints them). The plan
file holds each worker's image before the switch, the new image's ID and the
CLI build, read once, before any worker is switched. **If the block stops** (a
failed build, a refused switch, an interrupted command), fix what its last
message names and paste the same block again with the same `team_tag`. It
skips the build and replays the recorded plan from the first worker not yet
switched: each switch that succeeds leaves `$plan.<worker>.done`, and a worker
with one is skipped. The interrupted worker is retried with its original
operands, which resumes its pending selection (or reports `unchanged` if it had
finished before its marker was written); the workers after it follow. Rereading
a worker's current image, or switching a finished worker while another's
switch is pending, would be refused, so never delete or edit the plan or its
markers to retry. A failed build records no plan. A worker added later
with `pool add-worker` starts on the release's image; it, and a rebuilt team
image, take a new `team_tag` (so a new plan, read from the images the workers
run then) and the same block. A later Baton release brings a new
provider image: rebuild on its `reference` and switch again.

## Register the project and create the first Run

Select fresh UUIDv4 values for `team_id` and `project_id`, and keep them: the
catalog knows your team and project by them. `source_dir` is the implementation
worker's `nominated_source` in the instance's deployment,
`$instance_dir/deployment.json` (normally `<instance>/repo/source-<worker_id>`),
not the original project path. Register with stable request IDs so a retry is
the same request:

```sh
team_id=$(uuidgen -r)
project_id=$(uuidgen -r)
echo "team_id=$team_id project_id=$project_id" >> "$HOME/baton/config/ids.txt"
source_dir=$(python3 -c 'import json,sys; print(next(w["deployment"]["nominated_source"] for w in json.load(open(sys.argv[1]))["workers"] if w["worker_id"] == sys.argv[2]))' \
  "$instance_dir/deployment.json" claude-team-impl)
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
  --job-scope src --test-scope tests \
  --verification 'sh tests/verify.sh' \
  --request-file "$HOME/baton/config/first-run-request.json"
"$baton" status --instance "$selector"
"$baton" tui --instance "$selector"
```

Replace the statement, acceptance, scopes and verification command with your
project's actual task and runnable check before submission. Retain the creation
reply's Job and Run IDs; `job status J --instance "$selector"` reads that Job.
A successful submission is not completion or acceptance; the TUI shows execution,
review and any required owner action. Repeat the original request file/operands
if the creation reply is lost. From here, [Effective Baton](docs/EFFECTIVE-BATON.md)
covers working with Baton day to day.

## Known limits of this release

- `pool compose-worker` still needs the image fields named explicitly;
  `pool add-worker` reads them from the image record as defaults.
- A release is certified by its full test suite, not yet by a real end-to-end
  installation on a fresh machine.
