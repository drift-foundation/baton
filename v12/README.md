# Baton v12

Baton schedules engineering work across a pool of workers and records each Job’s progress from nomination through review and integration.

- [Effective Baton](docs/EFFECTIVE-BATON.md) — start here: how owners and copilots work with Baton.
- [Using Baton effectively](docs/effective_baton/README.md) — how-to index for operators.
- [INSTALL.md](INSTALL.md) — install a release on a new machine, from prerequisites to a first Run.
- [Broker accounts](docs/BROKER-ACCOUNTS.md) — provider accounts, the broker root and its checks.
- [Worker instructions](../docs/V12-WORKER-INSTRUCTIONS.md) — the instructions every worker receives with its Run.

## Getting started

From nothing to a first reviewed Job, using a release archive
(`baton-<version>-linux-x86_64.tar.gz`). [INSTALL.md](INSTALL.md) is the full
procedure; it ships at the top of the archive. Below, `baton-v12-stack` is the
installed `<instance>/distro/baton-v12-stack`, `I` is the instance's `instance.json`,
and `J`/`R` are a Job's display ID and a Run's UUID.

1. **Prerequisites.** Linux x86-64, Docker with your account in the `docker`
   group, `tar`, `sha256sum`, `uuidgen`, Git for your project, and the provider CLI
   accounts you will use. Nothing Baton-related needs to exist beforehand. See
   [INSTALL.md](INSTALL.md#prerequisites).
2. **Unpack and build the worker images.** From the unpacked archive,
   `baton-v12-stack pool install-images --request-id <uuid> --state /abs/image-state`
   builds the two worker images on your machine and writes
   `/abs/image-state/worker-images.json`. See
   [INSTALL.md](INSTALL.md#unpack-and-install-the-worker-images).
3. **Bootstrap the instance.** `baton-v12-stack instance bootstrap --example-inputs`
   prints the minimal inputs document;
   `baton-v12-stack instance bootstrap --inputs inputs.json --project <project> --repository-source /abs/project --channel release`
   installs the unpacked runtime into `~/baton-instances/<project>/instance` and clones your project
   repository into the instance (`--destination <folder>` places the project's directory in another
   folder than `~/baton-instances`; it is never the instance directory itself). The instance is
   named by its project and keeps that path for its whole life
   ([INSTALL.md](INSTALL.md#where-state-goes)).
4. **Provider accounts.** With no broker yet,
   `baton-v12-stack account add claude-acme --instance I --request-id <new-uuid>` creates
   the broker root and runs `claude auth login` (or `codex login --device-auth` for a
   `codex-*` account) once. With an existing broker in `~/.config/baton/broker`,
   `baton-v12-stack account list --instance I` shows its accounts and the same
   `account add` registers each without logging in again. Then
   `baton-v12-stack account check --instance I`. See
   [INSTALL.md](INSTALL.md#provider-accounts-and-the-broker) and
   [Broker accounts](docs/BROKER-ACCOUNTS.md).
5. **Workers.** With the instance stopped,
   `baton-v12-stack pool add-worker claude-acme-impl --instance I --request-id <new-uuid> --role implementation --account claude-acme --model claude-opus-5-5 --reasoning-level medium --reported-identity claude-opus-5-5 --template implementation-review/4 --images /abs/image-state --network <worker network> --workspace-group <group> --verification 'sh tests/verify.sh'`,
   then a second worker, best by another vendor (a worker's `--role` restricts nothing: any
   worker may implement or review, never its own work; add several workers per account so a
   Job rarely waits for the worker that holds its context), with
   `baton-v12-stack pool add-worker codex-acme-review --instance I --request-id <new-uuid> --role review --account codex-acme --model gpt-6.3-astra --reasoning-level medium --reported-identity gpt-6.3-astra --template implementation-review/4`
   (every worker names its `--reasoning-level`; there is no default);
   a model the release's model catalog does not know goes in the instance's own overlay
   `<instance>/config/model-catalog.json` (see [INSTALL.md](INSTALL.md#add-workers); apply it to configured
   workers with `baton-v12-stack pool refresh --instance I`);
   `baton-v12-stack pool check --instance I` says whether the pool can schedule, and
   `baton-v12-stack pool remove-worker W --instance I --request-id <new-uuid>` removes one.
   Each worker attempt's `$TMPDIR` is disk-backed, executable scratch of 20 GiB by default;
   `baton-v12-stack pool set-temp-space --instance I --bytes 42949672960` (40 GiB) changes it
   from the next attempt.
6. **Register the project.** `baton-v12-stack catalog register-team --instance I --team T --name 'My team' --request-id first-team`,
   then `catalog register-project` with the implementation worker's source.
   See [INSTALL.md](INSTALL.md#register-the-project-and-create-the-first-run).
7. **Start and watch.** `baton-v12-stack instance start --instance I`, then
   `baton-v12-stack tui --instance I` (or `baton-v12-stack monitor --instance I`).
   Capture ideas quickly as parked Jobs, no Run and no worker needed:
   `baton-v12-stack job create --instance I --title T --objective TEXT --request-id <new-uuid>`
   (`job revise J` sharpens one, `job schedule J` starts it; `baton-v12-stack job create --help`
   shows the parked form and `--from FILE` for many).
8. **First Job.** Create it with `job create --schedule --template implementation-review/4` (the template is
   required; there is no default) as shown in
   [INSTALL.md](INSTALL.md#register-the-project-and-create-the-first-run), and follow it
   with `baton-v12-stack job status J --instance I` and the TUI. The TUI's Job headline
   carries the review verdict: READY FOR INTEGRATION (or
   `ALL PHASES COMPLETE · REVIEW ACCEPTED`) once review accepts the candidate. Then
   record the integration and archive the Job
   ([Finish and archive](docs/effective_baton/finish-and-archive.md)).
9. **Ways of working.** [Effective Baton](docs/EFFECTIVE-BATON.md) covers handoffs,
   rulings, review rounds and evidence, and ends with a section for your AGENTS.md.

### Moving to a later release

There is no in-place upgrade. The NEW release's `baton-v12-stack job export --instance <old instance.json> --output <file>`,
run from its unpacked archive, reads the old instance read-only and writes every Job (open, parked, closed
and archived, with its threads) to one versioned JSON file; install the new release fresh, then `baton-v12-stack job load --instance I --input <file> --request-id <new-uuid>`
loads them (closed Jobs closed, open Jobs parked; a second load changes nothing). A file of another
export version is converted by an importer first ([JOB-EXPORT.md](docs/JOB-EXPORT.md),
[INSTALL.md](INSTALL.md#move-to-a-later-release)).

### A second instance on the same machine

A second team can run its own instance beside an existing one on the same machine. Each instance is
named by the project it serves:

```
~/baton-instances/
    <project>/                           the first instance
    <other-project>/                     the second team's instance
```

1. Unpack a release and run its bundle's `baton-v12-stack instance bootstrap --inputs <inputs.json>
   --project <other-project> --channel release --repository-source <team repository>`
   (an installed bundle installs itself when `--distro` is omitted, and refuses without
   `--repository-source` or `--no-repositories`), with a worker pool capped so both instances'
   combined load fits the provider accounts.
2. Register the team and project in that instance's catalog, register each shared account with
   `baton-v12-stack account add <account> --instance <instance.json> --request-id <new-uuid>`
   (it registers the existing login without logging in again), and run
   `baton-v12-stack account check --instance <instance.json>`; it must list the same broker accounts.
3. The team operates its own stack and TUI, always naming its instance explicitly
   (`--instance ~/baton-instances/<other-project>/instance/instance.json`).

**Credentials.** Subscription OAuth refresh tokens rotate on every refresh, so each provider
account must have exactly one refresher. Instances on one broker root serialize refreshes per
account through the broker's lock and give workers access tokens only
([Broker accounts](docs/BROKER-ACCOUNTS.md)). Run both instances as the same user on the same
broker root, and never log in to those accounts anywhere else. The broker root is a versioned
contract (currently 2, recorded in each release's MANIFEST.json): releases on either side must keep working with
it, and a release that finds a newer, incompatible contract refuses rather than rewriting it. Each
instance's credential-source registry names the root as `broker_root`, `account check` prints
it, and a second copy of an account's login in a known instance location is refused with its path
and fix ([runbook: adding a second instance on this box](docs/BROKER-ACCOUNTS.md#adding-a-second-instance-on-this-box)).

**Kept separate per instance:** stores, state, logs, worker container names and networks,
workspace and scratch roots. Worker images are shared by digest.
