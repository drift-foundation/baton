# First-class project ownership — proposal for owner review

2026-11-29. Source baseline: `a0930310fcf790e6bda818bf52d2946ff7d8f1b6`.
This is a design candidate, not an accepted specification, implemented capability,
independent verdict or deployment instruction. The only candidate change is this
file. No tests, live Jobs, configuration, other plans or Git history are changed.

## 1. Accepted boundary and relation to W9901

The delivered owner task selects stable project IDs, human project names and
exactly one accountable team per project. A team may own multiple projects,
including projects sharing one repository. Direct Job creation selects a project;
starting parked Work inherits its project. Legacy Jobs lacking a binding remain
visible as **Unassigned**. CLI and TUI offer project filters; all-projects rows
show Job name, project, team and status. These requirements are settled, not
questions for the owner to answer again.

Read together:

- [DESIGN ID-1 and ID-5](DESIGN.md): Work, Job and attempt identities remain
  distinct; ordinary creation retains an OS-random UUIDv4 and original operands
  before dispatch, replays its complete original receipt and refuses changed
  intent. Principals, scoped role authority, repository access and capacity are
  separate; ambiguous authorization fails closed.
- [W9901 consolidated plan](../work/records/2026/08/finding-v12-isolated-agent-workers/findings/finding-v12-team-hierarchy-shared-approvers/CONSOLIDATED-PLAN.md),
  sections 3, 6, 7 Stage 3 and 8 U1: stable explicit associations, shared-team
  responsibility, principal/scope reuse and no inferred repository hierarchy.
  U1 historically leaves cardinality and authoritative association open. This
  task's explicit shared-team ruling resolves the one-team/many-projects and
  shared-repository cases; it does not resolve every multi-root or reassignment
  policy. Do not carry forward a strict project↔team↔repository bijection.
- W9901's sections 2–3 preserve team access/knowledge boundaries and the
  member → project → team → Slawomir response path; section 5 preserves project
  > team > global pool-policy specificity. Project identity supplies an eventual
  key for these consumers, not their implementation or authority. W9901's staged
  sequence and umbrella acceptance remain intact. Its isolated two-repository
  cross-team proof is a different, larger proof than the shared-repository case
  below; neither replaces the other.

Broader team hierarchy/inheritance, cross-team messaging, phase-plan redesign,
pool scheduling, migration or rebinding of live Jobs, release tags and general
repository/multi-root management are out of scope. This plan neither edits
DESIGN nor approves a specification delta; approved deltas must precede dependent
implementation. Shared ownership never authorizes a shared mutable checkout or
relaxes existing isolation, overlap, review independence or principal capacity.

## 2. Source trace and present gaps

Paths below are relative to `v12/`; symbols identify the inspected source, so
reviewers can recheck after line movement. Comments describing historical shared
Work behavior must be read against current executable paths.

| Concern | Actual source and behavior | Required extension |
| --- | --- | --- |
| Ordinary CLI creation | `python/tools/job_manager.py`: `_create`, `_creation_request`, `_created`, `_answer_requests`; `python/tools/creation_ports.py`: `retain_request` durably retains UUID and operands before dispatch. Serving requests use `job_manager/creation_requests.py`: `record`, `pending`, `settle`. | Resolve an explicit project to a stable ID, retain it in caller intent and carry it through both direct and queued admission. |
| Reservation/replay | `python/src/baton_v12/job_manager/creation.py`: `_asked`, `intent_of`, `create_template_job`, `_reserved`, `_owned`, `_completed`. Completed replay precedes deployment derivation; creation reserves before external Work/binding effects. `schema.py`: `template_jobs` stores request/digests, Work, state and outcome; `jobs` has no project field. | Extend the versioned intent, reservation and receipt with project/binding facts; do not put project only in a display configuration. |
| Work identity | `creation.py`: `generated_work_id` derives ordinary Work from authority UUID and Job ID; `job_work_of` follows creation/retry lineage and deliberately excludes old non-generated Work. `python/tools/creation_ports.py`: `DeploymentDerivation` uses the generated Work. | Preserve this path for direct creation; an explicit existing-Work path needs the parked-Work binding contract, not a rename or unchecked override. |
| Authorization and deployment | `python/tools/fresh_attempt_ports.py`: `WorkAuthorization.work_of`, `minted_by`, `create_work`; `python/tools/creation_ports.py`: `NewJobBinding.create_binding`, `_entry`. Current port checks configured producer route eligibility and publishes installed base/target/worker bindings. `python/src/baton_v12/authority/core.py`: `authorize`, `authorization_decision`, `create_work`; `principals.py`: `AuthorizationDecision`, `DEPLOYMENT_SCOPE`. | Route eligibility and an installed source are insufficient project-selection authority. Add explicit catalog-backed project/scope authorization without giving user input authority to choose arbitrary scopes or grants. |
| Durable authority | `python/src/baton_v12/authority/schema.py`: `work.scope`, `work_creation`, `capability`, `authorization_decision`; `core.py`: `create_work` records bootstrap creation provenance separately from authorized acts. No first-class project catalog/Work project association exists in these inspected schemas. | Add an authority-owned catalog and immutable Work association with attributable creation/selection decisions. Do not mislabel bootstrap provenance as an authenticated project choice. |
| Parked Work | `authority/core.py`: `CLOSED_PHASES`, `UNCLAIMABLE_PHASES`, `create_work`, `claim`, `project_work`; parked is an unclaimable scheduler state. `python/tools/work_command.py`: `_list` reads Work with label predicates. | A parked phase alone does not supply a start-Job binding or project inheritance protocol. Labels are not project ownership. |
| Status | `python/src/baton_v12/job_manager/projection.py`: `materialized`, `status`; `documents.py`: `job_status`; `manual_status.py`: `combine`. `python/tools/job_status.py`: `read` calls the shared durable `read_status` API. Current ordinary status construction does not expose a project/team association. | Extend the shared snapshot and supported read API, including offline and manual/legacy handling, rather than letting viewers infer associations from paths or names. |
| CLI/TUI rendering | `python/tools/job_manager.py`: `_status`; `job_viewer.py`: `read_snapshot`, `render_list`, `render_detail`; `job_observation.py`: `job_view` owns status/headline interpretation. `job_tui.py`: `view_of`, `settle`, `_list_blocks`, `source_from`; selection is keyed by Job ID and `_list_blocks` currently labels rows with that ID. | Consume shared name/project/team fields and apply identical ID predicates. Coordinate with the separate names-only TUI work; do not duplicate its naming logic or change it in this candidate. |

The trace establishes seams and gaps, not live-instance facts or a claim that
existing tests cover projects. No authority database was inspected or modified.

## 3. Proposed durable model

All representations and operation names below are proposals for review.

1. **Project catalog, owned by Authority.** Key a project by `(authority_uuid,
   project_id)`, with an opaque UUIDv4 allocated and retained before registration
   dispatch; never derive it from display name, team, repository path or release
   number. Retain nonblank `display_name`, exactly one `owning_team_id`, catalog
   revision, creation operation and accountable actor/decision provenance. Team
   identity is a separately registered stable reference, not a participant alias.
   A minimal explicit team reference/name/scope mapping suffices here; do not
   implement a hierarchy to obtain it. Multiple projects may reference the same
   team. There is no uniqueness constraint on team or repository across projects.
2. **Work association, owned by Authority.** New project-aware Work carries one
   immutable `project_id`, with the admitted catalog revision, team ID and
   authorization-decision reference. Bind it atomically with Work creation or
   through the parked-Work design's authorized initial association operation.
   A project's owning team is immutable in this initial slice. Names may be
   revised only through an approved catalog operation; revisions never change IDs
   or historical admission receipts. Existing unbound Work is not backfilled.
3. **Work-to-Job binding, coordinated by the Job manager.** Persist
   `authority_uuid`, `work_id`, `job_id`, `project_id`, admitted team/catalog
   revision, creation/start operation ID, intent digest and Authority binding
   receipt reference. A Job has one binding; its project agrees exactly with its
   Work. Authority owns the association; the Job store retains a validated
   admission snapshot for restart and offline status, not a second editable
   project catalog. Job execution stages/attempts inherit this immutable binding.
4. **Separate source and execution facts.** Keep existing input/base/target and
   worker bindings. Two project records may use the same installed repository;
   project selection never selects a new base, image, credential or source root
   implicitly. Validate that the selected project is allowed for the installed
   source and acting role. Shared source identity does not merge Jobs or Work.

Proposed initial policy: prohibit project deletion, project-team transfer and
Work/Job project reassignment. This bounds replay and historical responsibility;
future owner-selected transfer needs a separate audited contract. UUIDs are never
recycled. Missing or inconsistent catalog references are integrity problems,
not evidence that a known bound Job is Unassigned.

## 4. Selection, authority and admission

Direct creation requires an explicit project ID. A UI may offer names and resolve
a choice read-only, but the dispatched and retained request carries the exact ID;
never select by current directory, team, repository, matching Job name, last used
project or a singleton default. If name convenience is approved, ambiguous names
must refuse with candidate IDs. Human display names are not uniqueness keys.

Proposed catalog registration/name changes are owner-only initially. Ordinary Job
creation needs an authenticated principal with an explicit project-create-Job
capability resolved in the catalog's configured project scope. Team membership
alone is insufficient. The trusted resolver supplies the effective scope; the
caller supplies only project identity. The decision retains principal, acting
role, project, team, effective scope, grant provenance and policy generation.
Reuse `AuthorizationDecision` semantics; do not count aliases as principals or
infer authorization from a visible catalog row. Exact capability spelling and
provisioning are owner choices in section 9.

Before first admission, verify authority namespace, catalog record, one owning
team, project/source compatibility, selection authorization and existing Work
agreement where applicable. New authorization and the Authority-owned association
must be decided consistently under its transaction. Recheck race-sensitive facts
when committing; ambiguity, revoked permission or a stale unaccepted selection
refuses before publishing a runnable Job. Deployment binding still validates
actual servability. A valid project does not waive task, source, acceptance,
review, resource, cancellation or execution-limit checks.

For direct creation, keep the existing generated Work ID and creation provenance.
For starting Work, obtain its project from Authority; no project override is
allowed (an optional asserted ID may only verify equality). The selected
project never becomes an additional actor, route endpoint or execution owner.

## 5. Exact replay, conflicts and restart

The client retains the Job UUID, project ID, mode (`direct` or `start-work`),
existing Work identity/start selection when relevant, original display name and
all other creation operands before dispatch. Include those fields in the
canonical request digest. Catalog-derived names, team resolution and provenance
are captured admission facts, not newly resolved caller operands on every retry.
Version this addition explicitly; do not reinterpret old request digests.

| Boundary or conflict | Required proposed result |
| --- | --- |
| Same UUID and identical completed request, including after lost reply/restart | Return the complete original durable creation receipt with the same Work, Job, project, team and binding references. No extra Work, binding, submission, queue entry or execution. Do not re-resolve current display names or deployment inputs to replace that receipt. Apply normal read access to its disclosure; replay grants no new mutation authority. |
| Same UUID, different project, name, Work, mode or other intent | Refuse before additional effects, even if the old request is pending/refused. Never redirect a UUID to the other project. Different intent requires a new UUID; it does not erase the first reservation. |
| Crash after reservation, Authority association, deployment binding or submission, before receipt | Recover the same operation under exclusive instance ownership. Consult each owner's durable receipt and resume only missing effects. Revalidate authorization for new effects; retain an honest incomplete/held state if authority was lost. Do not reconstruct success from an installed file or mint another Work. |
| Concurrent identical creation/start | Reservation and owner idempotency keys elect one effect; all successful readers receive the same receipt. No two mutable admissions under one start selection. |
| Project missing/foreign, team ambiguous, Work project mismatch, unknown source permission | Refuse with the specific reason. No fallback to another project/team and no silent Unassigned assignment. |
| Catalog/name change after completed admission | Exact replay returns historical receipt unchanged. A status view may show a separately revisioned current name; the bound IDs/team and historical name remain inspectable. No receipt rewriting. |
| Missing snapshot/catalog during status | Show retained binding with its provenance/age, or explicit unknown/unavailable/integrity error. Never convert a failed read into “no Jobs” or “Unassigned.” |

Extend the current reservation → Authority → deployment → submission → completion
journal; do not attempt a transaction across stores or hold database locks during
external I/O (DESIGN DB-1–DB-3). Persist proposed admission binding facts before
making the submission runnable, and verify all owners agree. Cross-owner partial
states remain recoverable, attributable and non-runnable until admission is
complete. Completed creation replay is not an instruction to restart execution.
Retries/continuations remain subject to existing lifecycle and permission rules;
a new execution identity preserves the originating project via explicit lineage.

## 6. Parked-Work design handoff

The separate parked-Work design is Job
`411a08a2-d576-4039-8b56-f3a5f5fc30d3`. Its candidate text was not present among
this checkout's top-level v12 design plans; this document defines a proposed
interface for joined review, not a claim of agreement or delivery to that Job.
Do not modify that design or invent its lifecycle/completion policy here.

Provide it the following binding contract:

- Input: full Authority/Work identity, expected Work/project binding revision,
  client-retained Job UUID, start-operation identity, selected approved execution
  intent and authenticated actor. Read the Work's project; record it in the
  retained start intent so changed underlying facts cannot silently change replay.
- Work remains the original durable coordination object. Starting must bind the
  new Job to that Work, not call `generated_work_id` and create a replacement.
  Refuse a conflicting caller project. Unbound legacy Work cannot inherit a
  project: require a separately approved initial-association operation before
  first project-aware start, rather than guessing from labels/repository/team.
- Authority atomically checks the parked/start eligibility and association and
  reserves a unique execution selection for that Work. Manager admission journals
  its receipt and the project binding before a Job is runnable. The parked-Work
  owner defines the exact phase transition and eligibility predicate. No claim,
  unpark or closure may be inferred merely from registering the binding.
- Exact start replay returns the same Job/Work/binding. Two different UUIDs racing
  for the same start selection cannot both win. Later legitimate executions may
  use distinct selections under that design's explicit rules; do not impose a
  global one-Job-ever-per-Work constraint or invent automatic retries.
- Restart after either owner's reservation must recover the original selection
  or remain visibly incomplete. Preserve original conversation, acceptance and
  lifecycle. Terminal execution alone does not close the Work/objective.

Joined acceptance must settle this interface against the parked-Work candidate
before implementing the start path. Project catalog/direct creation can be
reviewed separately; shared `creation.py`, Authority and binding edits require
serialized integration and explicit file ownership. Names-only TUI work owns its
name projection/rendering change; this design consumes that resulting field.

## 7. Read models, CLI and TUI

Propose a versioned shared status extension with `job_id`, `job_name`,
`work_ref`, and `project_binding` containing binding state, project/team IDs,
display names, revision/provenance and any lookup failure. Keep existing execution
status/headline calculation in `job_observation.job_view`; project selection must
not alter status meaning or equate a completed attempt with accepted delivery.
Read-only consumers must never create catalog rows or repair bindings.

Proposed CLI options on the supported status/list/view surfaces: `--project ID`,
`--all-projects` (default) and `--unassigned`, mutually exclusive. The TUI has the
same All projects / selected project / Unassigned choices, with the active choice
visible. This is proposed syntax, not an available command. Use exact stable-ID
predicates in the shared read/filter layer so JSON, text and TUI agree. Project
filters show every accessible bound Job with that ID, regardless of name/status;
filtering is not a new visibility grant. Unknown IDs give an explicit error;
known empty projects give an honest empty result.

All-projects rows show **Job name | Project | Team | Status**. Full IDs remain in
structured output and details; use a short ID disambiguator when names collide.
Narrow terminals may wrap rows but must preserve project/team attribution in the
row or immediately available detail. TUI selection stays keyed by Job ID across
refresh, reorder and duplicate names. Changing a filter intentionally clears or
moves a now-excluded selection; do not show an excluded Job as a vanished ghost
row. Preserve stale/disconnected banners and distinguish incomplete snapshots
from known-empty results. No new rich dashboard is needed.

For a successfully read legacy Job with no durable project binding, emit
`project_id: null`, binding state `unassigned`, and display **Unassigned**.
Display team as `Unknown (no project binding)` unless independent durable team
evidence exists, in which case label its provenance. Show a missing legacy Job
name as `Unnamed` with its existing ID; never invent a name from the repository.
Legacy Jobs stay in All projects and Unassigned, outside specific project
filters. Preserve all original IDs, receipts, status and execution behavior.
An older status producer lacking the field is distinguishable as “binding
unavailable,” not proof of an unassigned canonical record. Manual and installed
legacy submissions remain visible; this slice does not force them through a new
creation operation or migrate them.

## 8. Worked acceptance and focused verification plan

Fixture: one Authority A, stable team T named `Baton`, one installed repository R,
and two registered projects with distinct retained UUIDs P12 and P13 named
**Baton-v12** and **Baton-v13**, both owned by T and authorized for R. P12/P13 and
J12/J13 below stand for full persisted UUIDs, not names used as keys.

1. An authorized actor creates J12 selecting P12 and J13 selecting P13. Each Job
   has the human name **Design review**, identical permitted source selection R
   and otherwise separately retained creation intent. Distinct direct Work IDs
   W12/W13 are derived as today. Verify the Authority and admission bindings.
2. Record the complete creation receipts, stop/restart the fixture manager and
   reopen CLI/TUI readers from durable stores with no previous in-memory catalog
   or UI selection. Replay both exact retained requests after simulating lost
   replies. Verify unchanged project/Job/Work IDs and receipt equality, exactly
   two Jobs/two direct Works, and no additional submission or execution effects.
3. P12 filter returns J12 and excludes J13. P13 returns J13 and excludes J12.
   All projects displays these distinct rows, with actual fixture-derived status:

   | Job name | Project | Team | Status |
   | --- | --- | --- | --- |
   | Design review (J12) | Baton-v12 (P12) | Baton (T) | queued, if held queued by fixture |
   | Design review (J13) | Baton-v13 (P13) | Baton (T) | queued, if held queued by fixture |

   Names do not select either Job. Details expose full IDs and binding provenance.
   This fixture need not launch providers to prove durable association/filtering.
4. Repeat J12's UUID with P13: conflict and zero new effects. Use an unauthorized
   principal, unknown project, foreign Authority ID and mismatching Work binding:
   each refuses specifically. Same-name Jobs within one project must also retain
   distinct IDs; duplicate names never merge rows or selection state.
5. Add a retained legacy Job with no binding. All projects and Unassigned show it;
   P12/P13 do not. Inject catalog/read failure for a bound Job: it remains an
   attributed unavailable/integrity case, not a legacy Unassigned record.
6. Joined parked-Work fixture: parked Wp belongs to P13. Start with one retained
   selection and Job Jp, preserving Wp and inheriting P13/T. Restart at both
   reservation boundaries and replay; one Jp, unchanged Wp, no extra Work.
   Race a second start and attempt P12 override; neither duplicates/reassigns it.
   Parked-Work lifecycle expectations come from that plan's accepted contract.

Additional focused cases: catalog exact registration replay versus changed team;
blank names; rename while completed creation is replayed; revocation before an
unfinished effect; pending/refused request retries; concurrent identical starts;
crash at every cut in section 5; malformed/conflicting projection; offline status;
filter change and refresh with duplicate names, stale snapshots and narrow output.
Assert both returned data and absence of duplicate durable effects.

This candidate runs only the task's document assertion and diff/path inspection;
no product tests or live runs are claimed. Later implementation must read
`python/TESTING.md`, declare affected logical groups and use its prepared focused
recipes and accounting. Likely owning registries are authority, job_manager and
tools; confirm exact groups there before selecting tests. Retain collected and
executed counts, logs, ledger and source identity. No test changes are authorized
by this design task.

## 9. Owner choices and bounded delivery

These recommendations are intentionally not selected policy. They do not prevent
finishing this reviewable design, but block their dependent implementation.

| Choice | Recommendation and consequence | Dependent slice |
| --- | --- | --- |
| Project/team catalog stewardship and creation grants | Owner-only catalog registration initially; explicit project-scoped Job-creation grant for ordinary actors. Approve capability names, trusted authentication and minimal team/scope provisioning; do not silently reuse bootstrap authority. | A/B |
| Human project names | Permit duplicate display names, require IDs for mutations, disambiguate in views; approve audited rename semantics. Alternatively unique names simplify lookup but must never become identity. | A/D |
| Ownership changes/archive | Keep owning team and Work/Job association immutable; no delete/transfer/archive operation in first slice. A future transfer requires explicit historical/live responsibility policy. | A |
| Source compatibility | Explicit allowed project→installed source association; shared R is allowed, no arbitrary path selection. General multi-repository semantics remain deferred. | A/B |
| Work start contract | Accept section 6 jointly with Job `411a08a2-d576-4039-8b56-f3a5f5fc30d3`: durable binding, one selection winner and replay, without deciding that plan's lifecycle here. Select how legacy unbound parked Work receives its first authorized association. | C |

Proposed focused slices, with acceptance rather than broad refactoring:

- **A — catalog and authority association.** Authority schema/API, minimal
  project/team references and scoped decisions; exact registration/Work binding
  replay, same-team/shared-source cardinality, ambiguity and unauthorized refusal.
  No hierarchy. Approve relevant DESIGN delta first.
- **B — project-aware direct admission.** Creation request, retained client
  operands, serving queue, reservation/ports and complete receipt. One durable
  project per Job/Work; crash/replay/conflict proof through actual owner seams.
  Depends on A. Do not duplicate the existing admission journal.
- **C — parked-Work integration.** Jointly owned interface with the separate
  design; inherit association, retain original Work and unique start selection.
  Depends on accepted A/B and that design's start contract. Serialize overlapping
  authority/creation changes; no modification to its plan in this candidate.
- **D — shared status and project filters.** Versioned read projection then CLI
  and TUI consumption, consuming the independently delivered name field. Show
  four required columns, exact filters and honest legacy/unavailable cases.
  Depends on A/B contracts; coordinate overlapping viewer files with names-only
  work before edits. Read-only fixtures can be prepared against accepted shapes.
- **E — joined acceptance.** Independently review exact candidates and run the
  same-team/shared-repository restart case plus parked-Work integration. This
  proves this bounded feature, not W9901 completion or live-Job migration.

Independent reviewer must verify the cited source at the declared base, the
ID-1 replay constraints, ID-5 authority separation, W9901 U1/Stage-3 consistency
and the delivered owner's shared-team ruling. Review particularly the cross-store
cuts, legacy absence versus unavailable data, and parked-Work/name-only ownership
seams. Owner acceptance and implementation selection remain separate. Leave this
single-file candidate uncommitted for the adapter.
