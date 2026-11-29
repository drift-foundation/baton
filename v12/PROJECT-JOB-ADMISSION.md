# Ordinary Job project admission

Owner-selected slice B, 2026-11-29. New ordinary Jobs require `--project UUID`
on the existing host `manager create` command. The installation must name its
`owner_participant`; only its authenticated owner OS account may submit creation
requests. A host copilot uses that interface on owner approval. Team membership,
a participant name in a request, and worker messages do not grant creation.

Register a team and projects through the installed catalog interface, retaining
client-generated UUIDv4 values and operation IDs before dispatch:

```sh
baton-v12-stack catalog register-team --instance /absolute/instance.json \
  --team TEAM_UUID --name Baton --operation-id team-registration
baton-v12-stack catalog register-project --instance /absolute/instance.json \
  --project PROJECT_UUID --name Baton-v12 --team TEAM_UUID \
  --source /absolute/installed/source --operation-id project-registration
```

Supply `--project PROJECT_UUID` with the existing create operands (`--task`,
`--statement`, scopes and acceptance). Two Jobs may have the same display name;
each retains its own UUID and Work. `--request-file` retains the UUID, project
and all original operands before dispatch. Retry the same operands and request
file after a lost reply. Changed project selection requires a new Job UUID.
No project is inferred from the Job name, source or catalog cardinality.

The project must belong to this Authority and permit the selected implementation
worker's installed source. Selection does not choose an arbitrary repository.
The direct command and serving manager use the same admission path. The host
checks creation authority before queueing and again before performing effects.

`baton.v12.project-job-request/1` versions the project-aware creation intent.
The template resolver continues to consume its existing request contract.
Authority atomically creates the Work and its immutable project association,
including team, source, catalog revision and authenticated host provenance.
The Job manager journals that exact `baton.v12.project-job-binding/1` receipt
before submission can publish runnable stages. Existing reservations and owner
operation journals recover interruption without replacing Work or Job IDs.

The complete creation receipt includes `project_binding`. Supported Python reads
are `Authority.work_project(work_id)` and
`baton_v12.job_manager.creation.project_binding_of(store, job_id)`. The latter
reads the retained admission snapshot offline; it requires no live Authority
catalog. These reads return `None` for historical unbound records. They never
backfill an association. Completed pre-change creation requests still replay
their original complete receipts, without requiring a newly invented project.
Unfinished old requests cannot admit new unbound Jobs.

This slice adds no parked-Work start, project view/filter, transfer, catalog
stewardship policy, worker creation surface or live migration.
