# Provider account checks

An installed instance checks its accounts with
`baton-v12-stack account check --instance <instance.json>` (Job 04S; see
[Broker accounts](BROKER-ACCOUNTS.md)). This page describes the source-only
tool `python3 v12/python/tools/provider_checks.py` (from the repository root),
which checks the **non-interactive Baton broker credentials** the workers use
(Job 043, owner ruling) and keeps the opt-in live checks of interactive homes.
By default it reads the saved login only and launches no provider CLI. The
`just provider-checks` recipe is retired (04S) and names these commands.

## Which broker root (Job 049)

The first lines always name the broker root, where it came from, and its
contract ([Broker accounts](BROKER-ACCOUNTS.md#the-broker-root-contract)):

```text
broker root: ~/.config/baton/broker (named by ~/baton-instances/<project>/instance/config/credential-sources.json)
broker contract: root 2 (compatible with 1); this release 2
```

Name the instance with `--instance <destination>/<project>/instance/instance.json` (or
`BATON_INSTANCE=...`), or its registry with `--credential-sources PATH` (or
`BATON_CREDENTIAL_SOURCES=...`): the root is then the registry's `broker_root`
(or, for a registry written before 049, the one root its brokered sources share,
labelled `derived`). Without either, it is `$BATON_BROKER_ROOT` or the default,
labelled as such. Every `CUSTODY` line is a second copy of an account's login
found by the guard ([Broker accounts](BROKER-ACCOUNTS.md#one-copy-per-account-the-custody-guard)),
with its path and fix; a refused contract or any `CUSTODY` line exits 1.

```sh
BATON_INSTANCE="$HOME/baton-instances/<project>/instance/instance.json" python3 v12/python/tools/provider_checks.py
```

## Default: broker sources, timing only

With no configuration file the helper discovers the broker sources under the
broker root above (one `<label>` per source). The provider is inferred
from a `codex-` / `claude-` label prefix, otherwise from the credential file
inside (`auth.json` for Codex, `.credentials.json` for Claude); a source whose
provider cannot be inferred is reported by name and skipped. Interactive homes
(`~/.codex`, `~/.claude`, ...) are never discovered.

A broker source must have exactly one refresher, the credential broker (Job
03B), so **no CLI is ever launched in a broker source** -- not even when a
configuration entry asks for `"mode": "live"`. A broker source is any home under
the broker root, or any home holding the broker's own lock or in-flight marker
(`*.broker-lock`, `*.broker-inflight`), whatever its root. The check prints the
account's long-term [saved login](#saved-login-job-06q); a required login or an
unreadable source counts as a failure. Credential contents are never printed.

Every account section names the credential SOURCE it read, once per
subscription, so a green report cannot be mistaken for the workers'
credentials when it read something else:

```text
no config: discovered 2 broker sources under ~/.config/baton/broker
[codex/codex-pushcoin] source ~/.config/baton/broker/codex-pushcoin (broker, timing only)
  saved login present
[claude/claude-main] source ~/.config/baton/broker/claude-main (broker, timing only)
  LOGIN REQUIRED (refresh refused with invalid_grant); fix: `baton-v12-stack account login claude-main --instance /srv/baton/team-a/instance.json --broker-root /srv/baton/broker`
2 accounts, 2 checks, 1 failed/inconclusive
```

The first line names the configuration used (`config: <path>`) or says
`no config: discovered N broker sources`. With neither a configuration nor a
broker source the helper exits 2 naming both locations.

## Optional configuration and opt-in live checks

A JSON document at `${XDG_CONFIG_HOME:-$HOME/.config}/baton/provider-checks.json`
(or `--config PATH` / `PROVIDER_CHECKS_CONFIG`) replaces discovery:

```json
{
  "accounts": [
    {"provider": "codex", "label": "codex-pushcoin", "home": "/home/you/.config/baton/broker/codex-pushcoin"},
    {"provider": "claude", "label": "claude-interactive", "home": "/home/you/.claude", "mode": "live"}
  ]
}
```

`home` is an absolute path (resolved to its real path). Baton never expands `~`
(06I, owner 2026-12-19): a home that holds one is refused, naming your home directory;
omitted homes mean `$HOME/.codex` / `$HOME/.claude` and do not inherit
`CODEX_HOME` or `CLAUDE_CONFIG_DIR`. Do not put credentials in this file.

An entry's `mode` is `timing` or `live`. **Live is opt-in**: an entry runs the
saved-login and one live request only when it says `"mode": "live"`, or when it
names no mode and the helper runs with `--live`. Otherwise only its saved login
is read (the mode keeps its historical name `timing`). Live requests can consume usage and refresh the home's token; they never
reach a broker source. A live check of a missing home fails without CLI
execution. The selected home is passed to the provider CLI, which owns
credential lookup; the check does not attest a person's identity.

```sh
python3 v12/python/tools/provider_checks.py                                         # discovered broker sources
python3 v12/python/tools/provider_checks.py --config "$HOME/provider accounts.json"  # explicit configuration
python3 v12/python/tools/provider_checks.py --live --timeout 30
```

Missing (when named explicitly), empty or malformed configuration fails before
any CLI starts, with a setup pointer.

## Results and limits

Example presentation (illustrative, not a measured account result):

```text
[codex/codex-default]
  login: ok; live: usage-limited
  Weekly: 48% remaining; resets 2026-09-28 15:30:00 UTC
[claude/claude-default]
  login: ok; live: ok
2 accounts, 4 checks, 1 failed/inconclusive
Report completed: 2026-09-25 13:40:02 UTC
```

A saved login can pass while a live request fails. Both checks run for each
account even after an earlier failure. `usage-limited` distinguishes recognized
quota/rate-limit diagnostics from recognized `authentication-error` or
`not-logged-in`. Recognized local argument/settings/MCP errors are `invocation-error` with a
fixed setup hint. Unknown failures include the CLI exit code and a pointer to
these instructions; ambiguous or
unrecognized successful output is `inconclusive`. These diagnostic categories
are best-effort, not account-level billing or credential validity guarantees.
Raw output, account emails, tokens and response text are never printed.

For `invocation-error`, compare the installed provider's `--help` with the
probe options in `v12/python/tools/provider_checks.py`; check the CLI version before
changing account authentication. The Claude probe explicitly separates its
positional prompt from variadic options with `--`. An unclassified failure is
not evidence of invalid credentials: preserve the account label, check phase,
exit code and CLI version for investigation rather than sharing raw auth output.
After the reviewed correction, the owner's live-confirmation command is
`python3 v12/python/tools/provider_checks.py --live` (or the same optional private config path used before).
No author/reviewer live result is claimed.

Live success requires the CLI's structured successful terminal result and a
nonempty assistant response. It does not depend on model branding or exact
one-word formatting. Codex uses JSON events; Claude uses JSON stream events and its terminal result.
Exit codes: 0 means every login/live check passed, 1 means at least one failed/inconclusive,
2 means invalid/unavailable configuration or arguments, 130 means interrupted.

Each check has a 45-second wall-time bound by default (maximum configurable
300 seconds) and a 1 MiB combined capture limit. Cleanup terminates its POSIX
process group, allowing up to 0.5 seconds before SIGKILL and waiting for the
leader. Ctrl-C and SIGTERM stop the current check; later accounts are not run
on interruption. This bounds local processes in that group, not remote request
cancellation or descendants that deliberately escape the group.

Requests run in an empty temporary directory. The Codex live probe uses read-only sandboxing,
ephemeral sessions and ignores user execution config/rules; Claude disables
tools, hooks, MCP sources, skills and session persistence for this check.
Neither tests a project's full agent configuration. CLI-managed authentication
may perform its normal refresh or write its own metadata during a human-selected
live request; the helper never invokes login, logout or a refresh command.

Known credential, endpoint and alternate-backend environment overrides are
removed from **child** environments so an inherited API key does not silently
replace a selected saved login; parent environment is unchanged. This task
checks saved-login accounts, not ambient API-key/Bedrock/Vertex/Foundry setups.
Provider CLI/keychain semantics still apply. Timing mode reads only whether the credential file holds a long-term login and never prints a token value; live mode leaves credential lookup to the provider CLI.

## Saved login (Job 06Q)

A timing-mode account prints one line about its long-term login only, never a
token value and never the short-lived access token, which is refreshed
automatically at its next use. Every surface (this tool, `account list`,
`account check`, `account add` and the broker's `status`) asks the broker's one
lock-aware decision (`broker_accounts.Account.login_state`) and prints its one
fix (`login_fix`):

- `saved login present`: the credential file holds a refresh token (Claude
  `claudeAiOauth.refreshToken`, Codex `tokens.refresh_token`). For an interactive
  Codex home an `OPENAI_API_KEY` alone is also a login; a broker source is not,
  because the broker refreshes ChatGPT tokens and refuses a source without them.
  Whether the provider still accepts a saved refresh token is known only to the
  provider, so nothing more is claimed.
- `LOGIN REQUIRED (<reason>); fix: ...` only when a lapse is established: no
  saved login, no refresh token, an API key only (broker source), a refresh
  refused with `invalid_grant`, or an in-flight marker that outlives the broker
  lock (an interrupted refresh may have spent the refresh token).
- `cannot read saved login: <cause>; ...` when the login cannot be inspected (a
  directory that cannot be searched, a file or broker lock that cannot be opened)
  or its content cannot be parsed. That is never a lapse. Permission denied is
  fixed by the modes (`fix: chmod 700 <dir> && chmod 600 <file>`); any other
  inspection failure names `inspect: ls -la <dir>`; only content that was read and
  cannot be parsed is replaced, by an explicit `--force` login of that one account.

- `PROVIDER MISMATCH (...)` when the check names one provider and the account
  directory's `claude-`/`codex-` prefix the other. No command is printed (the
  other provider's file is not this account's login); correct the entry's
  `provider`. It counts as failed.

No printed fix ever replaces a healthy login. The one step that replaces a
login decides again under the broker lock immediately before writing: unless
forced for that account it replaces only a lapse found then, keeps a login that
became healthy meanwhile, and never replaces a source it cannot read. Each fix is an absolute, quoted
command for exactly this account in exactly the root the decision was made on. A
broker source is logged in through the broker's staged login:
`baton-v12-stack account login <account> --instance <instance.json> --broker-root <root>`
(with `--force` only for unparseable content) when the instance's own registry names this root (`account login` refuses a
`--broker-root` that is not the instance's root), otherwise
`<python> <absolute>/tools/broker_accounts.py --root <root> login <account>` (forced:
`... login <account> --force <account>`).
A forced login replaces only the one account it names. A source whose directory
has no `claude-`/`codex-` prefix is renamed first, so `login` can find it, and
only to a name that is not taken; when that name is an existing account no
command is printed, only why. An interactive home gets the provider's own login with its
config: `CLAUDE_CONFIG_DIR=<home> claude auth login` or
`CODEX_HOME=<home> codex login --device-auth`. Both non-present answers count as
failed. A live check's own `login:` result is its login state; when that says
`not-logged-in` or `authentication-error`, a `fix:` line names the home's login
command.

## Remaining allowance and reset times

Each account groups login/live status with readable session/weekly remaining
percentages and reset times labeled UTC. Only windows with usable remaining
allowance are shown; unavailable windows and reset-only rows are omitted. If no
window is usable, only login/live results appear for that account. One UTC
timestamp at the report end means local report completion, not simultaneous
measurement of the accounts. Raw source
identifiers, window-minute fields and repeated credit notices are omitted. Codex uses its supported
`account/rateLimits/read` interface through one bounded stdio app-server process
in the selected home. It sends initialization and the account read only; it
creates no thread or model turn. The app-server uses its own account/config
semantics; the live probe's ignore-config flags do not apply to this process.

Window duration determines the label: a positive duration below 24 hours is
`session`; 10080 minutes is `weekly`. Primary/secondary positions are not assumed
to mean session/week. Remaining is 100 minus a valid provider percentage. Only
the `codex` bucket is selected when multiple buckets are returned. Missing,
unsupported or ambiguous windows and invalid percentages are unavailable. A reset
at or before sample observation makes remaining unavailable and hides that row.
An absent or invalid reset is independently shown as not reported even when a
percentage is available.
Sample observation remains local check completion time internally for stale
validation; the final report timestamp is not proof of server-data freshness.

Claude collects public `rate_limit_event` fields from its existing live ping
stream; it makes no additional model request. A reported `five_hour` window maps
to session and `seven_day` to weekly. Fractional utilization becomes remaining
percentage. Model-specific limits, overage, token counts, costs and purchased
credits are never converted into aggregate subscription allowance. Credits stay
separate and their balance is not displayed or used.

These events may describe only the currently limiting window. A successful ping
does not guarantee either or both windows. Missing fields remain unavailable;
invalid/stale percentages, conflicting samples and missing/mismatched session
attribution never invent an allowance. Repeated identical samples are accepted.
The terminal result still determines live success, independently of quota data.
For a full human report, enter `/usage` in the selected Claude account. The helper
does not invoke that report, experimental snapshot requests or internal window
fields, and does not scrape terminal output or credentials.

Usage is informational and does not change the aggregate login/live exit code.
A timeout, missing CLI, RPC error or malformed response leaves usage unknown
internally and omits its rows; it is not an authentication verdict. Login/live
failures and their sanitized diagnostics remain visible. Codex runs up to three
bounded subprocesses per account (login, live, usage); Claude runs two. The same
time, output and process-group cleanup bounds apply to the usage query. No raw
RPC response or server diagnostic is printed.

The interfaces are described in the official
[Codex app-server documentation](https://learn.chatgpt.com/docs/app-server) and
[Claude status-line documentation](https://code.claude.com/docs/en/statusline).
Claude event names and fractional units are also documented in the official
[SDK types](https://raw.githubusercontent.com/anthropics/claude-agent-sdk-python/main/src/claude_agent_sdk/types.py)
and [wire parser](https://raw.githubusercontent.com/anthropics/claude-agent-sdk-python/main/src/claude_agent_sdk/_internal/message_parser.py).
Support was assessed from these references and installed source/help, without an
author live account read. Installed CLI or provider differences can leave usage unavailable.

## Verification and interface references

Fake CLI suite (no live calls):

```sh
cd v12 && just test-one tests.tools.test_provider_checks
```

The suite executes the real just recipe with fake CLIs and a disposable writable
XDG runtime directory. It covers spaces in paths, home selection, mixed results,
missing configuration/CLI/home, output bounds, timeout and interruption cleanup.
Usage cases cover the RPC handshake, notifications and unrelated response IDs,
reordered durations, invalid/stale values, missing buckets/windows, credits-only
data, server errors, early exit, malformed output and timeout descendant cleanup.
Claude cases also cover sparse events, session attribution, conflicting samples,
terminal failures, and collection from the existing ping without another process.
A parser-based Claude fake models variadic options and the positional prompt;
the old undelimited vector must fail while the corrected vector succeeds. This
is deterministic grammar coverage, not execution of Claude itself or proof of
the cause of any particular live failure.

CLI forms were checked against installed `codex exec --help`, `codex login
--help`, `claude --help`, and `claude auth status --help`, plus the official
[Codex command reference](https://developers.openai.com/codex/cli/reference),
[Codex non-interactive reference](https://developers.openai.com/codex/noninteractive)
and [Claude CLI reference](https://code.claude.com/docs/en/cli-reference).
