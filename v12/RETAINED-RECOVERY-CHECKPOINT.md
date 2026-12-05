# Retained recovery implementation checkpoint — 2026-12-04

Partial implementation; not release acceptance or a field retry.

The source driver previously required a managed `/4` producer task and pending
verification record. The new path reads frozen producer custody, retains the
historical `/2` task bytes, resolves a real Git bundle over the declared base,
and prepares a separate source record keyed by the fresh verification attempt.
The managed runner checks the approved context, image, candidate and command
before invoking preparation. Existing managed producer sources remain reusable.
No historical failure, checkpoint, approval or task record is rewritten.

Changed paths and reasons:

- `python/tools/private_verifier_source.py`: separate retained source preparation
  and common Git materialization; fresh-attempt source lookup.
- `python/tools/private_verifier_storage.py`: expose preparation through custody.
- `python/tools/recovery_execution.py`: call preparation after admission checks;
  also compare the declared context digest to the approved correction.
- `python/tests/tools/test_private_verifier_host.py`: three new regressions for
  old tasks without source records, mismatch refusal, replay, and failed-result
  exclusion from review. Existing expectations remain intact.

Evidence is fixture evidence, not actual Docker execution. Git repositories and
incremental bundles are genuine; Docker, quotas, mounts, producer assignment and
custody lookup are simulated by the existing host-composition fixture. No field
verification attempt or actual field outcome has been recorded.

Focused validation uses prepared Python 3.13 in
`/scratch/retained-recovery-venv`, with `TMPDIR=/scratch` and
`PYTHONDONTWRITEBYTECODE=1`. Affected groups: tools-pure and job_manager.

- Host-composition module: 16 executed, 16 passed, zero failures/errors/skips;
  4.522 seconds (`/scratch/retained-recovery-host-final.log`).
- Retained execution `OnlyTheApprovedCommandRunsAndOnlyOnce`: 7 executed,
  7 passed, zero failures/errors/skips; 3.342 seconds
  (`/scratch/retained-recovery-execution.log`).
- `sh v12/python/verify-private-verifier.sh`: exit 0, simulated intake smoke test.
- Initial combined focused run: 39 executed, three errors in the new fixture
  because its historical task used `/input/source` instead of the existing `/2`
  task contract's `source`; corrected and host tests rerun as above. Other 36
  tests passed. Initial duration 71.201 seconds; log retained at
  `/scratch/retained-recovery-focused.log`.
- Exact approved command `sh -ec "cd v12 && just test-one tests.tools.test_design_approval tests.tools.test_sticky_worker_assignment"`:
  23 executed, 23 passed, zero failures/errors/skips; 68.428 seconds
  (`/scratch/retained-recovery-approved.log`). This ran on the implementation
  checkout, not the absent field candidate and not inside real Docker.
- `git diff --check`: clean.

These are supported `test-one` runs, not accounted group runs; independent
collected-count ledgers are not claimed. Bulky logs and the per-file SHA-256
source snapshot are outside the proposal under `/scratch`; that scratch must be
retained by the host if it is needed after this worker is replaced.

## Missing qualification inputs and next milestone

The requested field head `878d640f881b0d019a785a2ae406c1a3752297c1` is absent
from this private Git object database. The base object is present. The worker
has neither a Docker executable nor `/var/run/docker.sock`. The delivered input
contains this Job's task/assignment/handoff and source, not an identified export
of the field producer's frozen proposal, historical task, failure, approval and
checkpoint. No immutable verifier image identity or disposable host provisioner
configuration was supplied for that field qualification.

The bounded next milestone is a joined supported-admission regression using
real custody and the new preparation path, followed by a reproducible disposable
host qualification for the exact specified proposal and approved command. The
current new fixture reaches the managed runner directly; it does not yet prove
that joined admission path or independent reviewer delivery. No release verdict
is warranted until those acceptance requirements are completed.

Needed from the reviewer: identify the read-only field export and selected host
qualification inputs (immutable image, Docker endpoint, enforced storage/quota
provisioner), or identify the host qualification executor/evidence handback
surface. Keep actual field retry and deployment outside this Job. Do not invent
those bindings from the candidate hashes or substitute fixture success.

## Continuation under ruling 32722 — 2026-12-04

The owner ruling supersedes the missing-input blocker above: field export,
immutable image and real Docker qualification are host-operator inputs. They do
not block delivery of the implementation for independent review. Actual Docker
outcome and evidence must still be posted before release; no field attempt or
outcome is claimed here.

The joined regression now starts an actual fixture producer using its original
`/2` `git-line` task, retains its failed proposal and real Git bundle through
ordinary custody, admits recovery with the supported owner command, and drives
the concrete source, storage, resources and managed verifier owners. It checks
candidate/command/image mismatch refusal before execution, fresh-attempt source
binding, replay without a second execution, preservation of the original task,
checkpoint, custody, failure and decision, and delivery to the independent
review workload only after a verified pass. A renewed failure is retained and
cannot reach that reviewer. Scripted provider verdicts and simulated Docker HTTP,
quotas and mount flags remain fixture evidence, not actual Docker qualification.

The joined test exposed and corrected two source-preparation gaps: historical
`git-line` tasks also use retained Git transport; absent outputs in real frozen
manifests have null artifacts and must be ignored when selecting the candidate.
Existing test expectations and defect coverage remain intact. The test changes
are in `python/tests/job_manager/test_retained_recovery_execution.py` and
`python/tests/tools/test_private_verifier_host.py`; affected groups are
`job_manager`, `tools-pure`, and the existing `manager-pure` intake smoke gate.
No new test module or registry entry is needed.

The reproducible host entry is `python/tools/qualify_retained_recovery.py`, with
explicit export/admission factory, disposable root, Docker socket, enforced
storage capability, candidate identity, image and approved argv. It uses the
supported retained materialize/execute/handoff operations and records the actual
fresh attempt and result; it cannot create an approval or accept a review. See
[RETAINED-RECOVERY-QUALIFICATION.md](RETAINED-RECOVERY-QUALIFICATION.md) for the
exact field command, host adapter contract and evidence handback requirements.
The joined fixture also exercises this entry through simulated HTTP, including
its refusal and failed-result branches. Its result is expressly fixture evidence.

Current verification logs, focused collection/count ledgers, source identities
and implementation handoff are delivered outside the proposal in the native
response attachments. Earlier scratch paths above describe the prior turn only;
they are not claimed to remain available after replacement.
