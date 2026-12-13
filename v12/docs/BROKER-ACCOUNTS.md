# Broker accounts

`just broker-accounts SUBCOMMAND [ACCOUNT...]` (or
`python3 v12/python/tools/broker_accounts.py ...`) operates the credential
broker's dedicated account sources (Job 03B). It is safe to rerun at any time:
with every account healthy, each subcommand changes nothing and says so.

## Root and accounts

The root defaults to `~/.config/baton/broker`. Override it with
`BATON_BROKER_ROOT=/path` or `--root /path` (the flag wins). Accounts are the
root's subdirectories named `claude-*` or `codex-*`; the prefix selects the
provider. The source is `<account>/.credentials.json` (Claude,
`claude-oauth-broker`) or `<account>/auth.json` (Codex, `codex-oauth-broker`).
Optional account names narrow the set. Instances on different roots share
nothing; instances on one root serialize per account through the broker's own
`<source>.broker-lock`.

## Subcommands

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
BATON_BROKER_ROOT=~/.config/baton/broker-b just broker-accounts status
just broker-accounts refresh
just broker-accounts login claude-main
just broker-accounts login --force codex-team
```
