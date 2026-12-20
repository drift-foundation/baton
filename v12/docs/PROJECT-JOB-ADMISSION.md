# Ordinary Job project admission

Owner-selected slice B, 2026-11-29. New ordinary Jobs require `--project UUID`
on the existing host `job create --schedule` command. The installation must name its
`owner_participant`; only its authenticated owner OS account may submit creation
requests. A host copilot uses that interface on owner approval. Team membership,
a participant name in a request, and worker messages do not grant creation.

Register a team and projects through the installed catalog interface, retaining
client-generated UUIDv4 values and operation IDs before dispatch:

```sh
baton-v12-stack catalog register-team --instance /absolute/instance.json \
  --team TEAM_UUID --name Baton --request-id team-registration
baton-v12-stack catalog register-project --instance /absolute/instance.json \
  --project PROJECT_UUID --name Baton-v12 --team TEAM_UUID \
  --source /absolute/installed/source --request-id project-registration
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

## Starting captured parked Work

`job schedule J` nominates one existing captured Work for an ordinary automatic
Job. Capture continues to use `Authority.capture_work`; this slice adds no capture
CLI or TUI backlog. Use the installed owner account and the installed instance
selector file:

```text
baton-v12-stack job schedule FULL-WORK-ID --instance /absolute/instance.json \
  --source-commit FULL-GIT-COMMIT --template implementation-review/4 --task "Implementation name" --job-scope v12 --test-scope v12/python/tests \
  --acceptance "Observable result" --request-file /owner-storage/start.json
baton-v12-stack job status FULL-WORK-ID --instance /absolute/instance.json
```

Nomination requires `--source-commit`: a full lowercase Git commit object ID
available in the registered project source. Branches, tags, abbreviated IDs,
missing objects and omission refuse before Job or Work reservation. There is no
installed-default or HEAD fallback. The receipt's `binding.project_source.revision`,
the delivered task's `declared_base` and the worker checkout name the same commit.
Different captured Works may select different commits on the same running instance;
existing Job pins remain unchanged. Parked capture stores no revision.

The original captured objective supplies the statement. There is no statement
replacement, project reassignment, relabelling, or MANUAL mode on this operation.
An optional `--project` only asserts equality with the captured project. Existing
template, verification, worker-selection, limit and wait operands remain available.
The owner chooses the executable scope and acceptance; both implementation and
independent review receive the original Work, project and team identities.

Reuse the request file and identical operands after a timeout, lost reply or
restart. The file retains the random Job UUID and complete original capture and
request. A serving manager consumes the same durable queue as direct admission;
`--no-wait` returns pending without cancelling it. Exact replay returns the full
original creation receipt. A second UUID cannot nominate the same Work again.

`job status J` is read-only. It returns capture, selection, activation, admission
state and the retained request for recovery, including the original Job UUID.
`nominated-admission-incomplete` is a retained selection awaiting completion,
not an executable backlog item. Eligibility or permission problems hold that
selection; no timeout silently withdraws it. Authority and Job-store reads are
separate snapshots, so a concurrent admission may briefly show incomplete.

The deterministic joined proof is `tests.tools.test_parked_work_nomination`
(`tools-pure`). It covers two captured Works, idle scheduling, installed owner
selection, all durable admission cuts, concurrent exact requests, conflicting
intent, a running-runtime restart and one implementation followed by independent
review. It uses real stores and scheduler with scripted provider/engine fixtures;
it does not certify live provider or Docker behavior. Related affected logical
groups are `authority` and `job_manager`.
