# Owner instance selector intake

Owner CLI input is made absolute in the caller's working directory and validated
with `instance.read` and `instance.verify` before dispatch or persistence.
`instance.selector_path` deliberately does not resolve symlinks: owner
canonical-selector authentication must still reject `current/instance.json`.
The serving manager and queue owners do not rewrite stored requests, preserving
exact absolute-request replay and collision checks.

## Inventory

| Commands | Persistence boundary |
| --- | --- |
| `settle-attempt` | `owner_settlement.enqueue`, including direct execution's initial reservation |
| `start-phase --request-id` | `owner_phase_start.enqueue` |
| `take-manual-control` | `manual_takeover.enqueue` |
| `withdraw-start` | `start_withdrawal.enqueue` |
| `mark-done` | `successful_done.mark`; authenticated actor, no raw selector stored |
| `archive-work`, `restore-work` | `job_archive.change`; authenticated actor, no raw selector stored |
| `cancel-job`, `cancel-status` | cancellation request/report; binding derives from validated destination, no raw selector stored |
| `prerequisite add/remove`, `prerequisites`, `dependents` | share mark-done's parser; Authority edges/read views, no raw selector stored |

The first four are the complete `tools` inventory of owner queues carrying the
selector itself. `stage_execution`'s integration queue carries eligibility and
target identities, not a CLI selector. Creation queues use `_instance_of` /
`creation_ports.instance_identity` to validate the installed destination and store
creation operands, not the raw selector. Admission drain/stop/resume queues derive
`instance_id` from the validated selector's absolute `destination`. `start-work`
also forwards the validated destination. These existing derived identities need
no selector rewrite. Other owner commands read selectors synchronously and do
not persist their spelling.

## Focused verification

`sh v12/python/verify-absolute-instance.sh` uses plain `python3 -B`, one test
process, and individual IDs in `tools-pure`. It covers new and already-stored
absolute requests for each selector queue, caller/manager working-directory
separation, current-link refusal, malformed selector and runtime refusals,
direct-recording command intake, and existing settlement/Start/withdrawal,
authentication, archive/DONE and cancellation behavior. Queue transport tests
simulate manager contention and final execution while using real selectors,
runtime verification, stores, enqueue, replay and answer processing. Direct
DONE/archive intake tests replace only the final mutation; existing behavior
tests exercise those mutations.

Set `BATON_ABSOLUTE_INSTANCE_SUMMARY` to retain the JSON accounting ledger and
adjacent before/after source identities, and retain the console log with them.
No host venv, frozen build, live engine/provider or whole-group run is selected.
