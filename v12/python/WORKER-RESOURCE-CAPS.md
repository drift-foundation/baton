# Execution worker CPU and RAM

New admissions use execution-limit generation 3: 2000 millicpus (2 CPUs) and
4294967296 bytes (4 GiB). Generations 0–2 keep 2000 millicpus and 2147483648
bytes. Time limits are unchanged from generation 2. Existing Jobs are never
upgraded in place; exact submission replay returns the original receipt and
limits, including after restart. OOM failure does not authorize changing pins.
A new Job is needed to give historical work a higher cap.

A worker deployment's `resource_bounds` contains both `cpu_millis` and
`memory_bytes`. Pool composition binds these values into the runtime profile
and its digest. Older deployments with no member explicitly use the bounded
compatibility envelope: 2 CPUs / 4 GiB for future Jobs, while historical Jobs
still launch with 2 CPUs / 2 GiB. Absence never means unlimited. An eligible
profile set uses the minimum ceiling per resource across its members so every
eligible worker can execute the admitted request. A worker rechecks its actual
configured ceiling at launch; incompatible configuration refuses without
clamping the admitted cap.

Each template role may declare `resource_limits`, with either or both fields.
The request surface is `overrides.execution_limits.worker_resources`, keyed by
phase kind, for example:

```json
{
  "execution_limits": {
    "worker_resources": {
      "implementation": {"cpu_millis": 2000, "memory_bytes": 4294967296},
      "review": {"cpu_millis": 750, "memory_bytes": 2147483648}
    }
  }
}
```

For each field, explicit phase request wins over the selected template role's
setting, then the versioned default. The profile is a ceiling, not an instruction
to consume its entire allowance. A default above the profile ceiling also refuses;
select a lower explicit cap. Phase keys are stage kinds, including `design-review`
separately from `review`, even though they share an assignment role. Different
requests/templates for the same role may select different caps.

CPU is an integer from 1 through 1000000 millicpus. RAM is an integer from 6 MiB
through 2^53−1 bytes. Booleans, floats, strings, nulls, unknown fields/phases,
phases outside the selected Job, and values above the profile ceiling refuse.
New admissions materialize both values for every stage in the persisted
`execution_limits.requested.worker_resources` map. The sealed launch context
carries this map and the generation; new ordinary phase launches also carry
`stage_kind` and the admitted `resource_bounds`. Job status and launch inspection
therefore show what was selected. Historical launch bytes remain unchanged.

Docker receives exactly one `--cpus` and one `--memory` operand. For example,
750 millicpus becomes `--cpus 0.75`; 4 GiB becomes `--memory 4294967296`.
`--memory` bounds RAM. This feature does not set `--memory-swap`; that distinct
Docker setting denotes total RAM plus swap, not a second spelling of RAM.
No running container is resized, restarted or replaced by this change.

## Installed pool rollout

On an installed instance (Job 099), `pool add-worker W ... --cpus 8 --memory 16G`
composes a worker with those ceilings (omitted: 2 CPUs / 4 GiB), and `pool
set-resources W --cpus N --memory SIZE --instance I` changes a configured
worker's ceilings on a stopped instance: the worker is recomposed in place under
a new runtime profile, live stages its old profile serves are remapped onto it
(`stage_image_upgrades`, as `pool upgrade-image` records them), and a new pool
generation is minted. Admitted Jobs keep their caps. `pool check` prints each
worker's caps; `job status` (`resources`) and the TUI Details print each phase's.
--cpus and --memory are parsed by one parser (`worker_resources.parsed`).

This proposal does not perform a live rollout. Install the matching host build
and worker image together: the worker launch reader must understand the new
resource fields. Before rollout, retain the installed deployment, image digests
and state using the site's normal backup procedure. Preserve old image/profile
workers for Jobs that still pin them. Do not edit stored Job limits or launch
files to repair an OOM-killed attempt.

Use the existing `baton-v12-stack pool compose-worker` command with the site's
ordinary deployment, image, credentials, workspace, task and template operands.
The new optional operands are:

```text
--cpu-millis 2000 --memory-bytes 4294967296
```

Omitting them produces the same new defaults. For a higher-ceiling worker use,
for example, `--cpu-millis 4000 --memory-bytes 8589934592`; a template must still
request more than the 2 CPU / 4 GiB defaults to use that allowance. Compose to a
fresh `--into` file, inspect `worker.deployment.resource_bounds` and its changed
`profile_digest`, then add it with `pool add-worker W --instance I --request-id O
--worker FILE` (04S: install document and bootstrap repeat; W is the document's
worker_id), or admit it into `deployment.json` alone with the compose command's
explicit `--admit`. Use a
new worker identity/participant according to the pool's ordinary identity rules;
adding a worker is not permission to overwrite an existing worker.

When a role now has multiple profiles, select eligible profile names explicitly
for new Jobs, using the existing `eligible_profiles` creation selection. Keep
historical profile registrations available for their pinned Jobs. Reusing an old
profile without resource fields follows the compatibility rule above, but an old
worker image cannot read new fields: upgrade the reader before new admissions.
After rollout, a separately selected execution should inspect Docker HostConfig
`Memory` and `NanoCpus` against the admitted record. The offline smoke proves
argument construction, not a live daemon's cgroup enforcement.

## Verification

`sh v12/python/verify-worker-resource-caps.sh` uses deterministic engine/provider
fixtures and real admission, stores, launch preparation and Docker argument
construction. It checks distinct phases and Jobs, template-role settings,
profile bounds, invalid requests, generation 0–2 replay, defaults, and restart.
It needs Python dependencies and Git, no live services. Set
`BATON_RESOURCE_CAPS_SUMMARY` to retain its accounting ledger. Prepared-interpreter
coverage belongs to `job_manager`, `manager-pure` and `tools-pure`.
