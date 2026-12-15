# Broker accounts

The installed `account` noun (Job 04S, owner approval 2026-12-15) operates the
credential broker's dedicated account sources (Job 03B) for one instance. It is
safe to rerun at any time: with every account healthy, each verb changes nothing
and says so. No output carries credential contents.

| Command | Does |
| --- | --- |
| `baton-v12-stack account list --instance I` | Every account in the instance's broker root: timing, needs-login, registered here. Read-only. |
| `baton-v12-stack account check --instance I` | Contract, custody guard and timing of the instance's registered accounts; exit 1 names each fix. Read-only. |
| `baton-v12-stack account add ACCOUNT --instance I --request-id O` | Logs the account in only when the root lacks it or it needs login, then registers it (the registry's one writer). |
| `baton-v12-stack account login ACCOUNT --instance I` | The `login` subcommand below, for one account; `--force` re-logs a healthy one. No `--request-id`. |
| `baton-v12-stack account refresh --instance I --request-id O` | The `refresh` subcommand below, for the instance's registered accounts. |
| `baton-v12-stack account remove ACCOUNT --instance I --request-id O` | Drops the registry entry; refused while a worker delivers the account; the root is untouched. |

`--request-id O` is a fresh UUID you generate: the same id with the same
arguments prints the original result and changes nothing, the same id with
other arguments refuses, and a refused request keeps no receipt (receipts live
under `<destination>/config/account-requests/`). The source recipes
`just broker-accounts` and `just provider-checks` are retired and name these
commands. `python3 v12/python/tools/broker_accounts.py` remains a source-only
tool operating on a root rather than an instance; its subcommands are described
below.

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
account the custody guard finds. A root written by a newer, incompatible
contract is refused (exit 2) and nothing in it is touched; `refresh` and `login`
also refuse (exit 1) while a second copy exists.

An instance names its root in its credential-source registry
(`baton.user-credential-sources/1`): the registry its workers name, else
`<destination>/config/credential-sources.json`. `account add` writes it (0600,
atomic, proved whole before it is published); do not hand-edit it:

```json
{"schema": "baton.user-credential-sources/1",
 "broker_root": "/home/<user>/.config/baton/broker",
 "sources": [{"provider": "operator-file", "reference": "claude-main",
              "path": "/home/<user>/.config/baton/broker/claude-main/.credentials.json",
              "format": "claude-oauth-broker", "token_endpoint": "https://...", "client_id": "..."}]}
```

With `broker_root` named, every brokered source must be exactly
`<broker_root>/<claude-*|codex-*>/<provider file>`; otherwise delivery and
`bootstrap` preflight refuse. A registry written before 049 may omit it, but its
brokered sources must still share one root. `account check` prints the
root and where it came from ([Provider checks](PROVIDER-CHECKS.md)).

## Subcommands

- `check`: the root's contract and the custody guard only. Exit 1 when a second
  copy is found (each `CUSTODY` line names its path and fix), 0 otherwise.
- `status`: per account, the token age, access expiry (Claude) or last refresh
  (Codex), whether `<source>.broker-inflight` is present, and whether modes are
  private (directory 0700, source 0600, owned by you). Timing only: no CLI is
  launched and nothing is refreshed. Accounts needing login are named.
- `refresh`: refreshes only accounts whose access token would not outlive the
  broker's delivery threshold (`MIN_WORKER_VALIDITY_SECONDS` +
  `MIN_REFRESH_MARGIN_SECONDS`), through `credential_broker.access_only` itself:
  same lock, in-flight marker and atomic 0600 write-back. Fresh accounts are not
  touched. Accounts needing login are skipped. Endpoints and client ids default
  to the values verified from the installed CLIs; override with
  `--claude-endpoint`, `--claude-client-id`, `--codex-endpoint`,
  `--codex-client-id`. A 4xx answer whose body says `invalid_grant` is recorded
  as `<source>.broker-relogin`.
- `login`: only for accounts that need it: source missing, in-flight marker
  present, or a recorded `invalid_grant`. `--force ACCOUNT` re-logs one healthy
  account. It sets the account directory to 0700 and runs exactly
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

  Stop the stack (`just stop`) before logging in, or accept that deliveries for
  that account refuse until the login completes.

The default endpoints and client ids were read from the installed CLIs
(Claude Code 2.1.346, Codex 0.174.0). The owner's live check (03B rollout,
section 5) confirms them; until then, treat them as verified offline only.

Exit status is 0 when nothing needs attention, 1 when an account failed or
still needs login, 2 for an unusable root or unknown account. Output never
contains a token value.

Example:

```sh
S=~/baton-instances/<ts>/instance/distro/baton-v12-stack
I=~/baton-instances/<ts>/instance/instance.json
"$S" account list --instance "$I"
"$S" account refresh --instance "$I" --request-id "$(uuidgen)"
"$S" account login claude-main --instance "$I"
"$S" account login codex-team --instance "$I" --force
```

## The broker root contract

Several instances, possibly running different releases, share one root, so the
root is a versioned contract: `credential_broker.BROKER_CONTRACT_VERSION`
(`v12/python/tools/credential_broker.py`), currently **2**. A release's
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
- **Refresh semantics.** Refresh only when the access token would not outlive
  `MIN_WORKER_VALIDITY_SECONDS` (7200) + `MIN_REFRESH_MARGIN_SECONDS` (1800), or
  a Codex `last_refresh` is near eight days old; store the rotated refresh token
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
| 1 | 03B/03D | Layout, shapes, lock, markers and refresh semantics above; no contract file. | 1 |
| 2 | 049 | The contract file; an instance registry names its `broker_root`; the custody guard. Nothing an implementation of 1 reads or writes changed. | 1 |

Rules every release follows:

1. A release implementing contract `N` uses a root whose `compatible_with` ≤ `N`,
   whatever its `version`; so releases with contracts 1 and 2 share one root.
2. A root whose `compatible_with` > `N` is a **newer, incompatible contract**:
   delivery and the `account` verbs refuse, before the source is
   opened, with the fix: upgrade that instance to a release whose broker contract
   is at least `compatible_with` (`just releases`, then
   `just deploy <instance> <version>`). The refusing release never writes the
   source, the markers or the contract file.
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
other out. Every `account` verb runs the
guard (`v12/python/tools/broker_custody.py`) and name each copy with its path and
fix. It reads only these **known locations** and never crawls a home directory:

- The instances root `~/baton-instances` (`BATON_INSTANCES_ROOT` overrides it):
  its immediate, non-symlink subdirectories `I`, plus an instance named with
  `--instance` (its destination and the destination's parent).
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

For another team's instance beside ours, same Unix user, same broker root and
accounts (see also the v12 README, "A second instance on the same machine").

1. **Check the root first.** From our instance:
   `baton-v12-stack account check --instance <our instance.json>` must show
   `broker contract: ...` (not REFUSED), no `CUSTODY` line and no account
   needing login.
2. **Install.** Unpack the release and run its `bootstrap` with
   `--destination ~/baton-instances/<team>-<ts>`. Cap the worker pool so both
   instances' combined concurrency fits the four accounts.
3. **Point it at the shared root.** For each shared account run
   `baton-v12-stack account add <account> --instance <team instance.json> --request-id <new-uuid>`
   (add `--broker-root <our root>` on the first one when the root is not the
   default). It registers the existing login without logging in again. Do not
   copy any `auth.json` or `.credentials.json` anywhere, and do not create a
   second root.
4. **Check it.**
   `baton-v12-stack account check --instance <team instance.json>` must print
   `broker root: <our root>`, the same accounts as ours, a non-refused contract
   and no `CUSTODY` line. Run it for our instance again; it now also scans the
   new instance.
5. **Operate.** The team names its instance explicitly on every command
   (`--instance .../instance.json`); `current` stays ours. Neither instance ever
   runs `claude auth login` or `codex login` outside `account add` / `account login`.
6. **Upgrades.** Either instance may run any release whose broker contract is
   compatible with the root. A release that refuses the root's contract names the
   release to deploy instead; never edit or delete `broker-contract.json` to get
   past it.
7. **Removing it.** Stop the team's stack, then delete its instance directory.
   The broker root and its accounts stay with us.

