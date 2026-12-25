# Broker accounts

The installed `account` noun operates the credential broker's dedicated account
sources for one instance. It is
safe to rerun at any time: with every account healthy, each verb changes nothing
and says so. No output carries credential contents.

| Command | Does |
| --- | --- |
| `baton-v12-stack account list --instance I` | Every account in the instance's broker root: saved login present or LOGIN REQUIRED with its fix, registered here. Read-only. |
| `baton-v12-stack account check --instance I` | Contract, custody guard and saved login of the instance's registered accounts; exit 1 names each fix. Read-only. |
| `baton-v12-stack account add ACCOUNT --instance I --request-id O` | Logs the account in only when the root lacks it or its login has lapsed, then registers it (the registry's one writer); a saved login that cannot be read is refused with its fix, never replaced. |
| `baton-v12-stack account login ACCOUNT --instance I` | The `login` subcommand below, for one account; `--force` re-logs a healthy one. An optional `--broker-root P` must be the instance's root (printed fixes name it, so they act only on the root they were decided on). No `--request-id`. |
| `baton-v12-stack account refresh --instance I --request-id O` | The `refresh` subcommand below, for the instance's registered accounts. |
| `baton-v12-stack account remove ACCOUNT --instance I --request-id O` | Drops the registry entry; refused while a worker delivers the account; the root is untouched. |
| `baton-v12-stack account pause ACCOUNT --instance I --request-id O` | Stops this instance admitting new attempts on the account's workers; running attempts finish. The root and other instances are untouched. |
| `baton-v12-stack account resume ACCOUNT --instance I --request-id O` | Ends this instance's pause; its workers take new attempts again. |

`--request-id O` is a fresh UUID you generate: the same id with the same
arguments prints the original result and changes nothing, the same id with
other arguments refuses, and a refused request keeps no receipt (receipts live
under `<destination>/<project>/instance/config/account-requests/`). `account pause` and
`account resume` follow the same rule, with the instance's Job store journal as
their receipt. An id is used once across all `account` verbs: `pause` and
`resume` refuse an id that `add`, `remove` or `refresh` already used, those
three refuse an id the Job store journal already holds, and each refusal prints
the same command under a fresh id.

## Root and accounts

The root defaults to `~/.config/baton/broker`. Override it with
`BATON_BROKER_ROOT=/path` or `--root /path` (the flag wins). Accounts are the
root's subdirectories named `claude-*` or `codex-*`; the prefix selects the
provider. The source is `<account>/.credentials.json` (Claude,
`claude-oauth-broker`) or `<account>/auth.json` (Codex, `codex-oauth-broker`).
Optional account names narrow the set. Instances on different roots share
nothing; instances on one root serialize per account through the broker's own
`<source>.broker-lock`.

Every run first prints the root, its contract (below) and any second copy of an
account the custody guard finds (`pause` and `resume` never open the root and
print none of it). A root written by a newer, incompatible
contract is refused (exit 2) and nothing in it is touched; `refresh` and `login`
also refuse (exit 1) while a second copy exists.

An instance names its root in its credential-source registry
(`baton.user-credential-sources/1`): the registry its workers name, else
`<destination>/<project>/instance/config/credential-sources.json`. `account add` writes it (0600,
atomic, proved whole before it is published); do not hand-edit it:

```json
{"schema": "baton.user-credential-sources/1",
 "broker_root": "<your home>/.config/baton/broker",
 "sources": [{"provider": "operator-file", "reference": "claude-main",
              "path": "<your home>/.config/baton/broker/claude-main/.credentials.json",
              "format": "claude-oauth-broker", "token_endpoint": "https://...", "client_id": "..."}]}
```

With `broker_root` named, every brokered source must be exactly
`<broker_root>/<claude-*|codex-*>/<provider file>`; otherwise delivery and
`bootstrap` preflight refuse. A registry written by a release older than broker contract 2 may omit it, but its
brokered sources must still share one root. `account check` prints the
root and where it came from.

## What the verbs do

`account check` runs `check` and `status` below for the instance's registered
accounts, `account list` runs `status` for every account in the root, and
`account refresh` and `account login` run `refresh` and `login`.

- `check`: the root's contract and the custody guard only. Exit 1 when a second
  copy is found (each `CUSTODY` line names its path and fix), 0 otherwise.
- `status`: per account, the long-term saved login (`saved login present`,
  `LOGIN REQUIRED (<reason>)` when no login, no refresh token, a refused
  refresh or an interrupted one establishes a lapse, or `cannot read saved
  login: <cause>` (permission denied: fixed by the modes; unparseable: only an
  explicit `login --force` replaces it), each with its exact fix), whether `<source>.broker-inflight` is present, and whether modes
  are private (directory 0700, source 0600, owned by you). The short-lived access
  token is refreshed at delivery, so its age and expiry are not shown. No
  CLI is launched and nothing is refreshed.
- `refresh`: refreshes only accounts whose access token would not outlive the
  broker's delivery threshold, max(7200, `--provider-turn-seconds`) + 1800
  (default: the 7200-second floor; a ceiling of 0 or less is refused with the
  retry; `account refresh` uses the instance's), through `credential_broker.access_only` itself:
  same lock, in-flight marker and atomic 0600 write-back. Fresh accounts are not
  touched. Accounts needing login are skipped. Endpoints and client ids default
  to the values verified from the installed CLIs; override with
  `--claude-endpoint`, `--claude-client-id`, `--codex-endpoint`,
  `--codex-client-id`. A 4xx answer whose body says `invalid_grant` is recorded
  as `<source>.broker-relogin`.
- `login`: only for accounts whose login has lapsed: no saved login, no refresh
  token, a surviving in-flight marker, or a recorded `invalid_grant`. A login that
  cannot be inspected or read is reported with its fix and never replaced unasked.
  The install step decides again under the broker lock just before writing, so a
  login that became healthy meanwhile is kept.
  `--force ACCOUNT` re-logs exactly that one account and selects no other. It sets the account directory to 0700 and runs exactly
  `CLAUDE_CONFIG_DIR=<staging> claude auth login` or
  `CODEX_HOME=<staging> codex login --device-auth` on your terminal, where
  `<staging>` is a fresh, empty 0700 directory under the root. The CLI never sees
  the old source, so it cannot refresh a possibly spent token. After exit 0 the
  staged login must pass the broker's shape check (access and refresh tokens
  present) and carry a refresh token different from the old source's. Only then,
  under the broker lock, is it installed with an atomic, fsynced 0600
  replacement, and the in-flight marker and `invalid_grant` record removed. On
  any failure the source and both markers stay as they were. The staging
  directory is always removed.

  Stop the stack (`baton-v12-stack instance stop --instance I`) before logging
  in, or accept that deliveries for that account refuse until the login completes.

## Pausing an account for one instance

When a subscription shared by
several instances is nearly exhausted, pause it for the instances that can wait:

```sh
"$S" account pause claude-main --instance "$I" --request-id "$(uuidgen)" --reason "conserve the weekly limit"
"$S" account resume claude-main --instance "$I" --request-id "$(uuidgen)"
```

- **What it stops.** This instance admits no new attempt on a worker that
  delivers the account. Attempts already running finish normally. The workers
  stay in the pool; nothing is removed, recomposed or re-accounted. Every
  new attempt is held the same way, also the ones that take no pool
  reservation of their own: a recovery analysis, a derived-result judge, and
  the preparation child an integration starts inside its own reservation.
  None starts while its account is paused, and one already admitted finishes.
- **An admitted attempt keeps its identity.** An admission records the role,
  the worker and the broker account it was decided for, and the attempt is
  delivered only under that same identity. A pooled attempt's identity is
  the one its reservation was journalled with. Every delivery is checked
  against it with the registry as it is at that moment, and the credential it
  hands over is held to the recorded selection in the same registry read,
  pair by pair: each credential reference of the worker (provider and
  reference together) is recorded with exactly what it resolved to when the
  attempt was validated, which is a broker account (its login file's path
  with links resolved and which account directory it is, by device and inode,
  not only the account's name, and the token endpoint and client id its
  refresh goes to, recorded as scheme, host and path plus a digest, never a
  query or fragment), or a plain source file
  (its real path and which file it is, by device and inode; never its
  contents), or nothing. A reference pointed at another account (also at the
  account another reference of the same worker uses), at an account of the
  same name under another broker root, at another login file in the same
  account directory, or through a link that was moved, an account whose
  token endpoint or client id was edited in the registry (no refresh is
  sent to the edited endpoint), switched from a broker
  account to a plain source file or back, pointed at another plain file, or
  whose plain file was replaced by another file at the same path delivers
  nothing and is held the same way, even when it changes at the last moment
  before the read. So is a reference removed from the registry and a
  registry that is missing or unreadable (removing the last account deletes
  the registry file): the attempt waits, and continues when the registry
  names the reference again. To restore a replaced plain file, put the same
  file back (a new file with the same contents is another file); editing
  your own plain file in place keeps it the same file and is accepted as
  your update. A token refresh or `account login` keeps the account the same
  source, because the account directory stays; moving a broker root or
  recreating an account directory does not, so do that when no attempt is
  waiting to start, or use the second way out below. Attempts admitted by a
  older release recorded the account's name only and keep running
  under it. An account directory or plain file that cannot be examined (for
  example a parent directory closed to the Baton user), a token endpoint
  that is not an https URL with a host, a client id that is not text and a
  registry that cannot be read are never treated as a match and never
  recorded; the wait says why, in the message and in the WAITING view: an
  attempt that meets one when it is first validated waits there, says the
  cause and prints the cancel and re-run commands, and starts by itself once
  the source can be examined; one that meets it later is held the same way
  until the source can be examined again. In a message that would otherwise be too long, very long paths and other
  values are shortened (beginning, end, length and a digest); the printed
  commands are always whole. A way to restore is printed only when restoring lets the
  attempt continue: a hold met while a Codex provider home was first being
  set up cannot be continued that way, so it prints only the cancel and
  re-run commands. A held attempt is never stuck: its wait always prints a
  second way out next to the restore, the two complete commands that cancel
  the held Run (`job cancel J --run R`) and then re-run the Job
  (`job replace-run`). Each command is printed on its own line after
  `Run exactly as shown:`, never inside a sentence, so it can be pasted as
  it stands even when the instance path contains a space or an apostrophe.
  The cancel names the Run it was printed for: pasting it again after you
  re-ran the Job does not touch the new Run. A worker that comes back
  selecting no credential reference at all is a change too: the attempt
  stays held to what it was admitted with.
  Use them when the original cannot be put back, for example after rotating
  a plain file, or when a file that did not exist at validation was created
  later. A reference that had no source at validation and gets one later is
  taken up by the attempt only if nothing else about the worker's
  references changed in the meantime; otherwise the attempt is held as
  above. Ending or cleaning up an attempt that never started reads no
  credential at all. A
  restart does not skip the check: only a runtime that was already started is
  not asked again. If the mapping changed, the delivery is held, not failed:
  the Run shows **WAITING** with `worker <W>'s account mapping changed`, the
  account it was admitted for, the account the worker delivers now, the
  statement that nothing was delivered, and the command that restores the
  mapping (or the plain statement that no supported command does and what to
  restore). No command re-admits an admitted attempt under another account.
  Restoring the mapping clears the diagnostic by itself and the attempt
  continues; a recovery analysis held this way continues too, and at its Job
  deadline goes to the owner as expired with "nothing was delivered".
- **Repair commands are fresh.** A printed `account add` or
  `pool remove-worker` repair carries a request id no earlier run has used, so
  a reference that goes missing a second time is repaired by running the
  command printed then. A command copied from an earlier diagnostic only
  replays its old receipt and changes nothing. `account add` and
  `account remove` record the workers' accounts again, so a worker held for
  an unresolved mapping continues without a restart.
- **Which workers.** ACCOUNT is the broker directory, as `account list` shows
  it. A worker that names the account by another credential reference (an
  alias in the registry), and a worker composed without a provider contract,
  are covered: each worker's broker account is resolved from the registry and
  recorded in the Job store when the stack starts and at every new pause. The
  analysis worker and the judges, which are configured beside the pool, are
  resolved and recorded the same way.
- **What it leaves alone.** The broker root, the account's login, its token
  refresh, the registry and every other instance. `pause` and `resume` do not
  open the root and do not run the contract check or the custody guard, so they
  work when those need attention. They are safe while the stack is serving:
  the scheduler reads the pause inside its own admission transaction.
- **What you see.** A Run whose only eligible workers are paused shows
  **WAITING** with `account <A> is paused`, who paused it and when, and the
  exact `account resume` command (`job status J` under `waiting`, the viewer
  and the TUI), also when its design was just approved. It is
  not a DECISION and not a silent QUEUED. If another eligible worker exists,
  scheduling uses it under the usual rules (reviewer diversity and tiers
  included), and the Run may then wait for that worker's capacity instead;
  that wait still names the paused account and its resume command, because
  either frees it. A Run whose recovery analysis, judge or integration
  preparation is held shows WAITING the same way, on the phase it belongs to.
  `job status J` reads the Job's current Runs from the Run selection whether
  or not a nomination exists, so a replacement Run's wait is shown too; if
  the selection cannot be read it says UNKNOWN and names
  `baton-v12-stack status --instance I`, never "no wait". A paused recovery analysis still counts its queue time: at its
  deadline it is delivered to the owner as expired.
  `account list` and `account check` print a `PAUSED` line per paused account
  with its workers and resume command; a pause is never counted as a fault and
  does not change their exit status. `pool drain-status` and the TUI workers
  page show the same.
- **Durable and attributed.** The pause is recorded in the instance's Job
  store with the authenticated owner, the time and the optional `--reason`. It
  survives a restart and stays until `account resume`. A worker added later on
  a paused account is paused from the start.
- **Idempotent.** The same `--request-id` with the same arguments prints the
  original result; with other arguments it refuses and prints the command
  under a fresh id. Pausing a paused account, or resuming one that is not
  paused, changes nothing and says so (exit 0).
- **Refused.** `pause` refuses an account that is not registered with this
  instance and names `account list`; both verbs refuse an instance that has no
  Job store yet. A new pause also refuses while any configured worker names a
  credential reference that does not resolve to a broker account (no registry,
  an unreadable registry, or a reference the registry does not hold): that
  worker could deliver the paused account unseen. The refusal names every such
  worker and reference with its remedy. It names `account add REFERENCE` only
  where that command would register exactly the missing reference in the
  registry the worker reads. Where it would not (the account's directory is
  already registered under another reference, so `account add` answers
  "already registered"; the worker reads another registry or none; the
  reference is not an `operator-file` account name), the refusal says that no
  supported command resolves it and what to do: remove the pool worker and add
  it again on a registered account, or correct the deployment for an analyst
  or a judge. If such a mapping appears while a pause is open, the worker is
  held by every open pause and the Run's WAITING detail lists it as its own
  cause with the same remedy.
- **A Job store that cannot be looked at.** `account list` and `account check`
  print `PAUSED unknown` and a fresh `add`, `remove` or `refresh` refuses when
  the instance's Job store exists but cannot be read, and also when its path
  is inaccessible (a permission, a parent that is not a directory, a link to
  nothing, or something that is not a file). The two are named apart, and an
  inaccessible path is never treated as "no Job store yet": restore access to
  the path, then rerun the command the refusal prints.
- **Registry damage.** Only a new pause reads the registry. `account resume`
  and a replayed request work when the registry is unreadable.

A pause differs from `pool lock --account`: a lock is for an
account that cannot serve at all, so a Run that only locked workers could take
is an owner DECISION; a pause is a choice to wait, so the Run shows WAITING. A
worker that is both locked and paused is locked.

The default endpoints and client ids were read from the provider CLIs the
release's worker images pin; they are verified offline, against those CLIs.

Exit status is 0 when nothing needs attention, 1 when an account failed or
still needs login, 2 for an unusable root or unknown account. Output never
contains a token value.

Example:

```sh
# <project>: your project's name
S="$HOME/baton-instances/<project>/instance/distro/baton-v12-stack"
I="$HOME/baton-instances/<project>/instance/instance.json"
"$S" account list --instance "$I"
"$S" account refresh --instance "$I" --request-id "$(uuidgen)"
"$S" account login claude-main --instance "$I"
"$S" account login codex-team --instance "$I" --force
```

## The broker root contract

Several instances, possibly running different releases, share one root, so the
root is a versioned contract, currently **2**. A release's
`MANIFEST.json` records it as its broker contract.

What the contract covers:

- **Layout and source shapes.** `<root>/<claude-*|codex-*>/<file>`: Claude
  `.credentials.json` (`claudeAiOauth` with `accessToken`, `refreshToken`,
  integer `expiresAt` in ms, non-empty `scopes`); Codex `auth.json` (`tokens`
  with `access_token` a JWT carrying `exp`, `refresh_token`, `id_token`;
  `last_refresh` an RFC 3339 instant). Directory 0700; source an ordinary file
  owned by the user, no group or other bits, at most 1 MiB, written only by
  atomic, fsynced same-directory replacement at 0600.
- **Lock and markers.** Every read for delivery and every refresh holds an
  exclusive `flock` on `<source>.broker-lock` and re-reads the source under it.
  `<source>.broker-inflight` exists from before a refresh grant until the newest
  refresh token is durable; a marker that survives its lock holder means a grant
  may have been spent, and every delivery refuses until a new login.
  `<source>.broker-relogin` records a definite `invalid_grant`.
- **Refresh semantics.** Every credential delivery is handed the delivering
  Run's provider-turn ceiling as a required parameter
  (`user_credentials.RunCeiling`), read in one place, its Job owner's
  `submission.boundary_seconds(jobs, run, "provider_turn")`: its
  `--provider-turn-seconds`, else its control profile's, else the instance
  default set by `pool set-provider-turn`, else this build's default. That holds
  for the pooled delivery (`account_identities.Delivery`) and its admission
  gate's in-use read, the bootstrap worker's direct provider, the integration
  worker and `account refresh` (which refreshes for the ceiling a Run created now
  takes). A delivery with no ceiling refuses before launch; there is no default.
  Its minimum validity is max(`MIN_WORKER_VALIDITY_SECONDS` (7200), the ceiling)
  (`user_credentials.delivery_validity_seconds`), and one formula,
  `user_credentials.required_validity_seconds` (that +
  `MIN_REFRESH_MARGIN_SECONDS`, 1800, via `credential_broker.required_seconds`),
  decides both when to refresh and whether a refreshed token may be
  delivered. Refresh only when the access token would not outlive the
  threshold, or a Codex `last_refresh` is near eight days old. When even the
  freshly refreshed token does not outlive it, the delivery is refused before
  launch, naming the Run's ceiling and the token's lifetime, with its commands
  as data: cancel the Run, create the Job that supersedes it, schedule that Job
  with `--provider-turn-seconds` at most the longest ceiling the token outlives
  by the same formula (`user_credentials.longest_turn`), and finish the old Job naming it (a replacement Run keeps the ceiling, and
  `job schedule` starts only a Job with no Run); when no ceiling fits (the
  token lives less than the floor plus the margin, 9000 seconds), cancel and
  `account refresh`, never a smaller ceiling. Store the rotated refresh token
  before anything else in the answer is validated; deliver to workers only the
  access-only derivative (Claude without `refreshToken`; Codex with
  `refresh_token` empty). Nothing outside the broker holds a refresh token.
- **The contract file.** `<root>/broker-contract.json`:
  `{"schema": "baton.broker-root-contract/1", "version": V, "compatible_with": C}`,
  written atomically at 0600 under `<root>/broker-contract.json.lock`. `V` is the
  newest contract that has written the root, `C` the oldest contract whose
  implementations may still share it. A root without the file is contract 1.

| Version | Release | Change | Compatible with |
| --- | --- | --- | --- |
| 1 | the first broker releases | Layout, shapes, lock, markers and refresh semantics above; no contract file. | 1 |
| 2 | later releases | The contract file; an instance registry names its `broker_root`; the custody guard. Nothing an implementation of 1 reads or writes changed. | 1 |

Rules every release follows:

1. A release implementing contract `N` uses a root whose `compatible_with` ≤ `N`,
   whatever its `version`; so releases with contracts 1 and 2 share one root.
2. A root whose `compatible_with` > `N` is a **newer, incompatible contract**:
   delivery and the `account` verbs refuse, before the source is
   opened. The fix is a release whose broker contract is at least
   `compatible_with`. **This page gives no upgrade command.** No command
   upgrades a release installation in place. A team
   moves to a later release by exporting its Jobs and loading them into a
   fresh installation of that release (`job export`, then `job load`; INSTALL.md,
   "Move to a later release"). Do not move or copy the
   instance directory to make the new one; its records hold absolute paths.
   The refusing release never writes the source, the markers or the contract file.
3. Before it writes a source (a refresh or a login), a release stamps the
   contract file, only ever raising `version` to its own and `compatible_with`
   to its own floor (`BROKER_CONTRACT_COMPATIBLE`, currently 1). A delivery that
   needs no refresh writes nothing.
4. A change that an older implementation would misread (a new source shape, a
   different lock, different refresh semantics) is a new version with
   `compatible_with` equal to it, and ships with an explicit migration run while
   every instance on the root is stopped. Additive changes keep
   `compatible_with`.

## One copy per account: the custody guard

Subscription refresh tokens rotate on every refresh, so a second copy of an
account's login is a second refresher, and either side's first refresh logs the
other out. Every `account` verb except `pause` and `resume` (which never open
the root) runs the
guard and names each copy with its path and
fix. It reads only these **known locations** and never crawls a home directory:

- The instances root `~/baton-instances` (`BATON_INSTANCES_ROOT` overrides it):
  its immediate, non-symlink subdirectories `I`, plus an instance named with
  `--instance` (its destination and the destination's parent). A `<project>`
  link naming an installation kept at an older directory name is skipped; the
  directory it points to is read once, as itself.
- Registries: every `credential_sources` named by a worker of
  `I/instance/deployment.json` (or, for a destination holding its deployment
  directly, `I/deployment.json`), and `I/config/credential-sources.json`.
- Loose copies: `I/config/{auth.json,.credentials.json}` and
  `I/config/*/{auth.json,.credentials.json}`.
- Worker homes named by those workers: `<credential_home>/credentials/*/*` and
  `<provider_home_root>/*/*/{auth.json,.credentials.json}`.

Faults:

- **second root**: a registry names a brokered source outside the shared root
  for an account the root also holds (same account directory name, same Codex
  `account_id`, or the same refresh token). Fix:
  `in <registry> set "broker_root": "<root>" and "path": "<root>/<account>/<file>", then rm -- <copy>`.
  A registry naming a refresh-capable login as a plain (unbrokered) source is
  also a second refresher. Fix:
  remove that entry from the registry and `rm -- <copy>`, then
  `baton-v12-stack account add <account> --instance <instance.json> --request-id <new-uuid>`,
  which logs it in under the root and registers it brokered.
- **copy**: a file in a loose-copy or worker-home location that carries a
  non-empty refresh token. Fix: `rm -- <copy>`; for a worker-home copy,
  `after the attempt has ended, rm -- <copy>`. A credential slot copy also says
  whether its attempt is STILL LIVE or has ended, read from the manager's
  `<credential_home>/credential-state/<attempt>.json` lifecycle record (that one
  JSON file, read-only; no store is opened); for a provider home it says this
  is not recorded there. Access-only derivatives carry no refresh token and are
  never faults.

Interactive homes (`~/.claude`, `~/.codex`) are outside the known locations:
never log in to a broker account there.

## Adding a second instance on this box

For another team's instance beside an existing one, run by the same Unix user
with the same broker root and accounts (see also the [operator README](../README.md#a-second-instance-on-the-same-machine)).

1. **Check the root first.** From the existing instance:
   `baton-v12-stack account check --instance <existing instance.json>` must show
   `broker contract: ...` (not REFUSED), no `CUSTODY` line and no account
   needing login.
2. **Install.** Unpack the release and run its `bootstrap` with
   `--project <project>`, where `<project>` is the team's project name; it installs
   into `~/baton-instances/<project>/instance`. Cap the worker pool so both
   instances' combined concurrency fits the shared accounts.
3. **Point it at the shared root.** For each shared account run
   `baton-v12-stack account add <account> --instance <team instance.json> --request-id <new-uuid>`
   (add `--broker-root <shared root>` on the first one when the root is not the
   default). It registers the existing login without logging in again. Do not
   copy any `auth.json` or `.credentials.json` anywhere, and do not create a
   second root.
4. **Check it.**
   `baton-v12-stack account check --instance <team instance.json>` must print
   `broker root: <shared root>`, the same accounts as the existing instance, a
   non-refused contract and no `CUSTODY` line. Run it for the existing instance
   again; it now also scans the new instance.
5. **Operate.** The team names its instance explicitly on every command
   (`--instance ~/baton-instances/<project>/instance/instance.json`). Neither instance ever
   runs `claude auth login` or `codex login` outside `account add` / `account login`.
6. **Upgrades.** Either instance may run any release whose broker contract is
   compatible with the root. A release that refuses the root's contract names the
   release to deploy instead; never edit or delete `broker-contract.json` to get
   past it.
7. **Removing it.** Stop the team's stack, then delete its instance directory.
   The broker root and its accounts stay, for the instances that still use them.

