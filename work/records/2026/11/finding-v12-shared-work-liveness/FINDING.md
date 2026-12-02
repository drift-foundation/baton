# Shared Job liveness and monitoring

## Owner direction — 2026-11-19

Research/design first; implementation only after explicit owner approval. One monitoring backend and structured read model shared by just status, existing text monitor and future TUI. Status is a one-shot snapshot; TUI refreshes and navigates the same facts. No duplicated collectors or independent liveness interpretation per UI. Cover all Jobs in the selected instance with attribution to stage/attempt and optional focused views. These are design requirements, not a claim of existing support.

Candidate signals: current operation; last worker/provider/tool event; elapsed operation time; per-container CPU and memory; cheap file-change counts where available. Quiet is not stuck, activity is not useful progress, and unknown must remain explicit. Do not expose sensitive content or command arguments; avoid repeated recursive scans and collecting separately in each client.

Owner assignment to codexpc: RESEARCH AND DESIGN ONLY. No product implementation until Slawomir explicitly approves the proposal. Claim as baton.codxpc with configured role impl; this Work outcome is a design report. Research existing publisher, snapshot/read model, just status, monitor, worker/provider/tool events and container telemetry. Design ONE shared monitoring backend/read model for all Jobs in an instance, attributed Job -> stage -> attempt; status renders one snapshot, monitor/TUI refresh the same model. No duplicate collection, liveness interpretation, container inspection or workspace scanning in each UI. Preserve structured versioning, timestamps/source/freshness, unavailable/unknown, and distinction between process health, activity and useful progress. Evaluate current operation, last worker/provider/tool activity, per-container CPU/memory, and cheap file-change signals. Do not assume current interfaces support these. Propose minimum useful increment and future TUI compatibility, costs/limits/privacy, safe sampling and focused deterministic acceptance. Existing records/design first; no live provider/engine operations, no live instance mutations, no Git mutation. Read-only source/evidence research and design documents only. If a deterministic experiment would materially help, describe it first rather than widening execution. Deliver concrete options with recommendation, reused components, confirmed gaps, proposed schema/API and migration/ownership boundaries, staged plan and explicit owner decisions. Post full status/evidence under this Work thread, then pass to baton.decide and verify claim released. Do not code while waiting for approval.

Ledger 2b077949-W385263; thread 2b077949-T385263. Related status presentation Work W385227; adoption pilot W321608. Research must inspect existing normative v12/DESIGN.md and monitoring work before proposing changes; do not revise normative specification without approved decision. Richer TUI implementation remains separate.

## 2026-11-19 — codexpc proposal, awaiting owner decision

Under E385264, source research found an existing all-Job publisher, bounded viewer and reusable worker_visibility projection. Status and monitor interpret freshness differently; richer operation/tool events and CPU/memory usage need new sources. DESIGN-PROPOSAL.md recommends one publisher and shared pure read model, existing-source migration first, optional collectors separately. RESEARCH-EVIDENCE.md and SOURCE-MANIFEST.json pin sources and limitations. This proposal does not approve implementation or supersede existing contracts. Owner decisions are enumerated in the proposal.

## Owner clarification — CLI execution stays

Owner clarification 2026-11-19: KEEP CLI-based agent execution. Do not migrate to Codex App Server, Claude Agent SDK or another execution interface to obtain monitoring. Lack of interactive status queries is acceptable. Research existing CLI output, retained logs/transcripts and documented CLI streaming/event modes as possible observation sources, without assuming current adapter exposes them. Current native labels workers run Claude CLI --print --output-format json inside Docker via Baton Python adapter; both roles use claude-fresh-implementation. Interactive K/codexpc v11 sessions are separate. Derive only supported observational facts from logs; identify source/session/attempt, observation time, freshness, missing/truncated/rotated streams and parser-version uncertainty. Log silence is not idle/stuck proof and emitted text is not proof of successful execution. Keep secrets/content out of public telemetry; prefer safe event metadata/counts. Any proposed CLI flag/output-format adjustment must document compatibility with final-result parsing, recovery and retained evidence, and remains design-only until owner approves. Preserve one shared collector/read model for status/monitor/future TUI. App Server/SDK capabilities may be noted as out-of-scope background, not a prerequisite or proposed migration.

## 2026-11-19 design refresh after M385265

Design refresh requested after owner CLI-only clarification M385267. Existing proposal is not rejected wholesale: preserve publisher/shared-model direction and original proposal as historical version. RESEARCH/DESIGN ONLY; NO implementation approval. Produce a focused addendum assessing actual pinned Claude CLI2.1.247 invocation (--print --output-format json) and intended Codex CLI support separately: existing stdout/stderr/transcripts/activity mailbox, documented CLI stream/event options, what can be observed without extra prompts, supported structured versus brittle inferred signals, and compatibility with result parsing/recovery. No SDK/App Server migration. Logs are an acceptable source; parsing belongs once in the shared collector/provider adapter, never each UI. State minimum useful liveness obtainable now versus requiring CLI flag/parser changes; justify unavailable signals. Do not assume current web docs equal pinned binaries. Reconsider whether the proposed minimum can deliver useful activity sooner with existing contract/model reuse, without automatically requiring a new envelope/full consumer migration; give bounded alternatives and recommendation, not an unrequested framework. Retain source attribution, freshness/unknown/quietness semantics and privacy. Cite official provider docs and exact repository paths; safe read-only inspection only, no live provider/engine operations or tests unless separately selected. Return addendum, revised explicit owner decisions and effort/risk assumptions in T385263, pass to baton.decide and release claim. Wait for owner approval before coding.

## 2026-11-19 — CLI-only addendum, proposed minimum revised

E385270 research completed in CLI-OBSERVABILITY-ADDENDUM.md. Original DESIGN-PROPOSAL.md remains historical and unchanged. Its recommended minimum requiring a new envelope/full migration is superseded as a recommendation by the addendum: reuse existing native-byte activity and current contracts first, optional retained-stream summaries or CLI event parsing separately. This does not approve implementation. Claude terminal/context parsers require coordinated changes before stream-json; current official docs are not proof of pinned 2.1.247 support. Codex spike and intended CLI support are assessed separately. Source hashes and references: evidence/cli-addendum-manifest.json. Explicit owner decisions remain pending.

## Owner approval — Option A implementation

Owner approval 2026-11-19: implement Option A of CLI-OBSERVABILITY-ADDENDUM.md. Reuse existing publisher, versioned JSON snapshot and activity sources. Share pure interpretation of Job outcomes/gates/failures, reported operation, attempt attribution, native-byte activity, known zero/unknown and freshness between just status and monitor, reusable by future TUI. Snapshot stale at age >=15 seconds using observation/publication time, independent of client refresh interval. Reading does not refresh timestamps; fresh publication never refreshes old agent activity. Keep CLI execution and existing JSON schemas unchanged; preserve current service-health checks for this slice. No SDK/App Server, new collectors, CLI flag/parser changes, raw transcript semantic parsing, metrics/watchers, new envelope or TUI implementation. This explicitly supersedes the research-only hold for Option A ONLY and the original proposal full-envelope minimum. Options B/C remain unapproved. Focused deterministic proof of shared outcomes, attribution, zero/unknown, stale boundary, old activity in fresh snapshot, terminal historical times and unchanged schemas. Coordinator reviews exact candidate independently; owner Git. Pin exact file ownership before edits and coordinate overlap; do not touch live instances or disturb labels. Post completion/status/evidence to T385263, pass to baton.decide, verify claim release.

## 2026-11-19 — Option A candidate implemented under E385275

M385273/OBS-2 implemented without broadening scope: shared pure outcomes/gates/failures, reported operation, attempt-bound native-byte activity and inclusive 15-second observation/publication freshness. JSON schemas, CLI and service health unchanged. Candidate and exact baseline are in candidate-option-a/manifest.json; final deterministic verification 299 tests, zero failures/errors/skips in 34.127696 seconds. Full limitations and historical failed iterations: HANDOFF-OPTION-A.md and evidence/option-a/. Awaiting independent review; not owner acceptance or deployment.


## 2026-11-19T18-59-06Z — review correction: missing test registry entry

Independent candidate hash check passes for all six paths. Suite.check_registry refuses the new tests.tools.test_job_observation module. Review review-2026-11-19T18-59-06Z.md requests bounded registry classification, focused proof and refreshed candidate; no final sign-off yet.

## 2026-11-19 — M385280 registry correction under E385282

Revalidated review-2026-11-19T18-59-06Z.md: the new test_job_observation module is absent from the accounted execution registry. Correction owns only tools/parallel_test.py under v12/python plus this dossier. Classify parallel/tools-pure: pure projections and case-owned temporary snapshot files, no shared fixture/resource, provider, engine or network. Preserve the six reviewed candidate files exactly; verify registry/group completeness and focused runner compatibility before delta handoff.

## 2026-11-19 — registry correction complete

M385280 blocker resolved: test_job_observation registered parallel/tools-pure with isolation rationale. Full registry/groups validate 188 modules; 72 runner regressions and seven exactly accounted module tests pass. Refreshed seven-path candidate manifest 7c1da2d2acc6aea1b3fd3e65b02eb6ab8ec21379ddc9462d361c72ad4d52c16f; original six hashes unchanged. Current handoff HANDOFF-OPTION-A.md; evidence/registry-correction includes initial wrapper error and successful rerun. Independent delta review pending.


## 2026-11-19T21-19-33Z — corrected Option A source accepted

review-2026-11-19T21-19-33Z.md accepts seven-path manifest 7c1da2d2… after independent hash/188-module registry checks and 299 prepared-interpreter tests (34.082s, no failures/errors/skips). Human checkpoint pending; no deployed-bundle claim.


## Plan and History owner requirement — 2026-11-23

Owner confirms two distinct human-facing views: Plan (selected phases, dependencies, roles and current position, including never-started work) and History (actual admissions, assignments, starts, questions, answers, continuations, reviews, failures and owner decisions, with phase/attempt identity and evidence links). Planned rounds must not masquerade as execution history. Reuse one shared read model for status, monitor and future TUI; separate authoritative stores need not be merged. Current snapshot exposes episode identities/endings but receipts only for the current episode. A blocked stage or missing current runtime does not establish that no prior execution occurred.

Owner approves bounded research/design with codexpc while the current Job continues: map existing owner records, identify missing facts/links, propose shared JSON, and assess deferred episode creation without breaking identity, replay or recovery. Deferred episode creation is an option to evaluate, not an implementation mandate. Review the proposal and coordinate overlapping paths before implementation. No current Job interruption or automatic recovery change.


## Role selection supersession — owner 2026-11-23

Supersedes the codexpc research assignment in M385803/E385804: K using explicitly selected Fable prepares the bounded Plan/History proposal; codexpc implements after owner/coordinator proposal review and explicit coding assignment. Existing research scope and no-product-edit boundary remain. Codexpc had no claim when rechecked; return queued Work to decide during interactive planning. K does not borrow an identity or claim as codexpc. Report model unavailability to owner; no silent fallback.


## 2026-11-23 — K Plan/History proposal, awaiting review and owner decisions

Under M385806 (no claim), K researched current records and wrote PLAN-HISTORY-PROPOSAL-2026-11-23.md; source hashes in evidence/plan-history-385806/source-manifest.json. Research/design only; nothing executed; no product, test, live or Git change. Findings: both views are derivable from existing owner records; eager episode identities (submission, correction, continuation) are the cause of planned rounds appearing as attempts; receipts are published for the live episode only; owner decisions, recovery items and lineage are absent from the snapshot. Gaps a read model cannot close: no cross-store total order, runtime/exchange timings lost at teardown, no actor on several operator acts. Recommendation (not approved): keep eager identities and separate planned rounds from recorded history in the shared read model; deferred episode creation assessed as feasible but costly and not sufficient alone. Open: design decision D1 and UX decisions U1–U14, enumerated in the proposal §8. No implementation is approved; codexpc codes only after proposal review and explicit assignment.


## Immutable plan versus execution identity — owner ruling 2026-11-23

Owner confirms: a plan is a possible future. Give the Job's selected plan and its phases stable identities; the plan is immutable. An owner-approved plan change creates a new immutable revision, preserving the earlier plan and the execution associated with it. A planned phase requires no preallocated execution episode/attempt merely because it exists. Create the execution identity atomically with the first actual admitted execution action (for example execution reservation), and link its history to the selected plan revision and phase. An admitted attempt can fail before a model runs; report that explicitly rather than calling admission a model start.

This supersedes the coordinator's E1-now recommendation and the proposal's pending D1 framing as the selected target semantics. It does not authorize an unreviewed storage migration or immediate product edits. K should revise the proposal and assess current scheduler/cancellation/continuation/recovery dependencies, define the precise admission boundary and compatibility/migration path, and propose bounded implementation slices. Distinguish plan identity from execution identity and recorded actions from projected future work. Existing native Job and accepted historical evidence stay unchanged. Any remaining product ambiguity returns to the owner, one question at a time.


## 2026-11-23 — K revised proposal (revision 2) after owner ruling

Under M385808, K wrote PLAN-HISTORY-PROPOSAL-REV2-2026-11-23.md (sha256 df0694aa890cffa368f523b6cdacfe7c2f36aa0c0bc0769c07034bf5651348ee). The original PLAN-HISTORY-PROPOSAL-2026-11-23.md is preserved unchanged; its E1 recommendation, D1 framing, slices and overlap statement are superseded, its record map, History event rules and gap list stand. Research/design only; nothing executed. Proposed boundary: the execution identity is written in the same Job-store transaction as the worker reservation (scheduler.reserve), after every guard, with ids still derived deterministically; correction, continuation, replacement and exclusion record endings and "round owed" without inserting successors. Legacy Jobs keep eager rows and are not rewritten; the rule is recorded per Job; a store generation step is needed and must be ordered with W385695's generation 10. Stale overlap statement corrected (W385625 in 580b85a8, W385695 checkpoint 1 in 6079ad78). One owner question raised: whether a plan revision is realized as a successor Job (A, recommended) or as revisions inside one Job (B). Not approved; no coding.


## Stable Job identity across plan revisions — owner ruling 2026-11-23

Owner selects revision-2 proposal option B as target semantics: a Job has an initial plan, and owner-approved changes revise that plan within the SAME Job. Changing the plan does not imply creating a successor Job. Each recorded plan revision is immutable; changing the selected plan appends a new approved revision rather than overwriting earlier bytes. Execution history stays linked to the revision and phase under which each action occurred. No automatic plan change; Slawomir approves changes.

This supersedes revision-2 §9 recommendation A and any proposed equivalence between plan revision and successor Job. Existing recovery successors and their accepted evidence remain historical facts, not retroactively renamed plan revisions. K must revise the target model and bounded delivery sequence, identify compatibility and recovery-contract implications, and separate required design amendments from implementation. This ruling does not itself authorize migrating a live store, rewriting history or changing the running native Job. Codexpc implementation remains pending revised proposal review and normative pinning.


## 2026-11-23 — K revised proposal (revision 3) after stable-Job-identity ruling

Under M385810, K wrote PLAN-HISTORY-PROPOSAL-REV3-2026-11-23.md (sha256 6f348138b5d31cf41ad3d795aa33f707fbf31b0bde511881badec221df9870ba). Both earlier proposals are preserved unchanged; revision 2's "a revision is a Job" mapping and recommendation A are superseded, its admission boundary, progress ladder, impact analysis and legacy rule stand. Research/design only; nothing executed; no DESIGN edit. Target: Job → appended immutable plan revisions → phases → attempts created at reservation and bound to the current revision under the same write lock; successors remain linked Jobs, never revisions. Mapped: submission contracts unchanged (submission creates revision 1); REC-7/8/9 not reinterpreted; coexistence needs mutual exclusion between a revision and a successor on one phase; bounds and clocks become per revision (largest consequence); one-phase-per-kind limit bounds what a revision can express; legacy Jobs get a derived revision 1 and are not revisable in first delivery; one store generation step, ordered with W385695. Five normative amendments (N1–N5) are required before implementation. Delivery stages A (read model, no store change), B (identity at admission), C (plan revision), D (History). One owner question raised: which changes a plan revision must be able to make. Not approved; no coding.


## Owner-controlled Job evolution — confirmed 2026-11-23

A Job may evolve arbitrarily under Slawomir's explicit approval, including its original objective, design, specification, inputs, acceptance criteria and execution plan. Slawomir decides whether to retain the Job identity, abandon it or create another Job. The system must not force a successor merely because the specification or requested outcome changes. Agents propose changes and impact; they do not silently redefine success.

Approved changes create new immutable revisions, preserving earlier requested scope, specification, plan, execution and verdicts. Earlier execution and acceptance remain bound to the exact revisions they evaluated. Each change explicitly identifies which prior results remain applicable and which need revalidation; prior success must not silently become proof of changed acceptance. Current execution cannot be retroactively relabelled as having run under new requirements.

This supersedes the coordinator's proposed exclusion of objective/acceptance changes, revision-3 §9 recommendation to exclude f, and its interpretation that specification evolution necessarily requires a different Job. It selects target semantics, not an immediate live migration or unreviewed product edit. K must revise the proposal, identify necessary normative amendments (including ID-1 implications), preserve the distinction between specification and plan revisions and show how their identities bind to execution and verdicts. Do not treat this ruling as approval of every separately proposed plan capability or its delivery order; those not already settled remain proposals. Current W385695 execution and historical recovery successors remain unchanged.


## 2026-11-23 — K revised proposal (revision 4) after whole-Job evolution ruling

Under M385812, K wrote PLAN-HISTORY-PROPOSAL-REV4-2026-11-23.md (sha256 6b2c86dc1dde22649af1b252373ecabffa4534095e9918ce712a299e61d4cb62). The original and revisions 2 and 3 are preserved unchanged; revision 3's fixed-specification statements and its exclusion of specification changes are superseded. Research/design only; nothing executed; no DESIGN edit. Target: the Job is a stable identity owning two append-only sequences — specification revisions (objective, specification, inputs, scope, acceptance, policy) and plan revisions, each plan naming the one specification it serves. One owner decision appends a plan revision, or a specification revision together with a plan revision. Attempts bind to the plan revision current at reservation; results to their attempt; verdicts to the candidate and to the specification revision assessed. A specification change requires an explicit carry-forward statement per earlier result (applies or revalidate; silence means revalidate); carry-forward adds a record and relabels nothing. Agents record proposals; only an owner decision changes what is current. Confirmed today: every offer already binds the Job's input/policy digests, but through one immutable Job row, and no verdict names the acceptance criteria it applied. Key implementation rule: readers resolve the specification through the attempt's own revision, never the current one. Eight normative amendments N1–N8 identified (ID-1, ID-4, SCH-1, REV-1..3, LIM-5/REC-8, REC-7..9, OBS-2, new revision requirement); Authority-side acceptance binding is open. Stages A1, B, C, E, D proposed. One owner question raised: whether a review verdict may be carried forward across a specification change or only work products. Not approved; no coding.


## Explicit owner carry-forward of review verdicts — confirmed 2026-11-23

Owner selects REV4 §9 option B: Slawomir may explicitly carry forward any prior result, including a review verdict, to a new specification revision. The decision records the exact result, target revision and reason. Original verdict bytes and attribution remain unchanged: reviewed against S1, accepted as applicable to S2 by an owner decision. Never present this as independent review of S2. Without explicit carry-forward the prior verdict does not satisfy changed requirements. Agents may recommend re-review and explain its risks; a specification revision alone must not force another review against the owner's explicit disposition.

This supersedes REV4 recommendation A (work products only) as the selected policy. K revises the completion rule, proposed normative amendment and carry-forward acceptance accordingly. No automatic carry-forward, product edit, live change or historical rewrite is authorized by this record. Other unresolved proposal questions remain open.


## 2026-11-23 — K revised proposal (revision 5, delta) after carry-forward ruling

Under M385814, K wrote PLAN-HISTORY-PROPOSAL-REV5-2026-11-23.md (sha256 e872665bae951908a696fcd70d5f2079187682966cd9f2e59afcd95d36f15abf), a delta on revision 4; all earlier files preserved unchanged; revision 4's recommendation A (work products only) withdrawn. Research/design only; nothing executed; no DESIGN edit. Carry-forward defined as an owner record exact on both ends (one result, one target specification revision), additive, any result kind, reason required, owner only, not transitive to later revisions; proposed additional rule that a verdict may be carried only with the candidate it assessed (derived from REV-2/REV-3, flagged as K's derivation). Completion rule: a phase is satisfied under the current specification natively or by explicit carry-forward, nothing else; a carried verdict forces no review, releases dependents, and is always displayed as owner carry-forward with independently_reviewed_against_current false. Normative amendment N4 redrafted as proposal text; carry-forward acceptance cases listed. Authority-side disposition binding remains open. Next owner question raised: may a Job be revised while an attempt is still running (A run across, recommended; B quiet first; C owner chooses per decision). Not approved; no coding.


## Revision activation at an execution boundary — owner confirmed 2026-11-23

The owner confirms two paths. Normal change: let current execution finish, then activate the approved revision. Urgent change: the owner explicitly stops running execution, Baton records the stop and confirms cessation, then activates the approved revision. Stopping an attempt does not automatically abandon the Job; preserve partial work/evidence available through supported ownership and retention paths so the same Job may continue. Docker termination alone is not proof that protocol settlement and resource exclusion have completed.

Approval and activation are distinct. A running assignment retains its original instructions, inputs, permissions, limits and specification/plan bindings; no change underneath the model. After the selected execution boundary, further execution uses the activated revision. No conflicting execution or hidden automatic recovery is authorized. Unknown cessation holds activation of affected work. Exact boundary selection across simultaneous phases, pending-revision behavior and stop API support must be specified by the revised proposal rather than guessed.

This supersedes REV5 §6 recommendation A's immediate activation while the old attempt runs as the chosen policy, and the preceding coordinator suggestion of immediately switching the current plan. K must verify whether existing supported operations can stop an attempt without permanently cancelling the Job, identify the bounded gap if not, and propose precise approval/activation/stop records and replay behavior. No product edit, live termination or migration is selected by this ruling.


## 2026-11-23 — K revised proposal (revision 6, delta) after activation ruling

Under M385816, K wrote PLAN-HISTORY-PROPOSAL-REV6-2026-11-23.md (sha256 0feacd3a2e6f72458f58d6817a6b27f8b438ce59cdcc1030701b3bc863c64985), a delta on revisions 4 and 5; all earlier files preserved unchanged. Research/design only; nothing executed or stopped; no DESIGN edit. Completion rule corrected: carry-forward changes a result's standing, never its outcome; only a favourable outcome with standing satisfies a phase and releases dependents; a carried changes-requested/rejected verdict keeps that outcome and (proposed) opens no automatic correction. Approval/activation: approved revisions are pending; approval closes new admission under the outgoing revision under the reservation's own write lock; activation is a separate manager act at a Job-wide boundary where every attempt live at approval has positively ceased, settled its ending, released its assignment and its reservation; unknown holds; one pending revision at a time; withdraw supported; deterministic ids and crash windows listed. Stop-path verification (code read at 6079ad78): no supported operation stops one attempt and leaves the Job able to continue — cancel-job and expiry are permanent Job fences; restart_abandoned_correction is correction-round-only, discards partial work and has no caller in src/ or tools/. Reusable: attempt-scoped cancel_attempt / fence_unstarted_attempt via request_cancellation (intent, Authority fence, then stop), level-triggered re-ordering, cessation records. Bounded gap S1–S4: attempt-scoped owner stop request, sweep selection, a stopped-attempt ending that leaves the Job open, and a partial-work disposition; two items open (custody of a stopped writer; composed ending for a cancelled attempt). New amendment N9; stage C split into C1–C6. Next owner question: on the normal path, does "let current execution finish" mean the attempts already running (A, recommended) or the current round through its verdict (B). Not approved; no coding.


## Pause-and-drain and paused Job clock — owner confirmed 2026-11-23

Owner selects pause-and-drain as a way to stop progression before deciding adjustments. A pause request immediately blocks new attempt admissions; already-admitted attempts finish and settle under their existing assignments and deadlines, retaining outputs/evidence. If implementation finishes while draining, its next review is not admitted. Once drained, the Job remains paused with the current plan unchanged. The owner can inspect, prepare and approve adjustments without a replacement plan being a prerequisite to pausing. Explicit resume is required, under the unchanged plan or an approved revision. Pause is not cancellation, abandonment, automatic recovery or permission to discard work.

Owner answers yes to suspending the Job deadline clock while paused. Already-admitted attempt deadlines remain enforced during draining. K must specify the exact pause-clock boundary (request versus completed drain), durable time accounting and restart/replay behavior; do not infer a ruling on those details or silently extend attempt deadlines. Distinguish active elapsed budget from suspended elapsed time and preserve original limits and prior evidence. No numeric limit adjustment selected.

This selects a pause control independent of revision approval and supersedes treating a prepared/approved replacement revision as necessary to stop new admission. REV6 §8 A/B/C has not been independently selected as a general revision policy; reconcile it with this pause workflow rather than asserting A was approved. Current native execution is unchanged: this is a design ruling, not an instruction to pause it. No product edits, live operations or migration selected.


## 2026-11-23 — K revised proposal (revision 7, delta) after pause-and-drain ruling

Under M385818, K wrote PLAN-HISTORY-PROPOSAL-REV7-2026-11-23.md (sha256 bd08946a7eddae21d9672b81e2004ca5dcf57b774db18eba2c086bfc6499000f), a delta on revisions 4–6; all earlier files preserved unchanged. Research/design only; nothing executed, paused or stopped; no DESIGN edit. Withdrawn: revision 6 §3.2 (approval closes admission) and §8 (A/B/C), neither owner-selected. Proposed: pause (owner) closes reservation under the existing write lock; draining attempts untouched; drained recorded by the manager on revision 6's settled-end facts, unknown keeps draining; resume (owner) reopens admission and is the only point a pending approved revision activates, in one transaction; approval alone changes nothing. Clock (proposed, not ruled): one suspension interval per pause from the recorded drained instant to the recorded resume, applied to the Job clock and every started stage clock (a stage clock otherwise runs on after its attempt and would defeat resume); invocation, command and token limits never suspended; limits and origins unchanged, deadlines derived as origin + limit + suspended time from journalled records job.pause/job.drained/job.resume; trusted-clock instants; manager outage creates no suspended time; resume under uncertain timing held. Proposed, not ruled: automatic failure analysis not dispatched while paused; approval does not imply pause. Amendment N10 (LIM-5) added, N9 revised; slices P1/P2 placed before revision slices. Next owner question: does the Job clock stop at drained (A, recommended) or at the pause request (B). Not approved; no coding; no live pause.


## Budget expiry requests owner disposition — confirmed 2026-11-23

Owner is concerned that automatic termination at a budget deadline wastes expensive productive work. Owner agrees to the recommended target policy: reaching the budget raises an owner decision item, marks execution over budget / owner decision pending, permits existing execution to continue and holds new admissions. Present elapsed time, attributable recent activity, retained outputs and known failures, distinguishing activity from proof of useful progress. Owner may extend, drain or stop.

Retain a separately selected hard ceiling as the final stop; its value is NOT yet selected. This is not unlimited execution authority. No automatic budget extension or automatic inference of progress from bytes alone. The clocks/layers covered, hard-ceiling enforcement and unanswered-owner behavior require explicit contract design before coding. This changes the target deadline policy and requires a normative amendment; it does not retroactively alter limits of current admitted Jobs, provider calls, commands or runtime leases. No live deadline change or termination action is selected.

REV7 §7 A was not approved: the owner introduced this budget-policy change in response. K must reconcile soft budget versus hard ceiling with pause/drain, preserve earlier actual execution and deadline evidence, and distinguish this new ruling from existing finite-limit contracts.


## Hard model-invocation ceiling — owner selected 2026-11-23

Owner selects 6 hours (21600 seconds) per model invocation as the hard ceiling for the proposed budget/owner-decision policy. It is an unattended-run safeguard, not the expected completion time. The normal budget prompts the owner earlier as recorded in the preceding ruling. At the hard ceiling, stop that invocation through the supported stop path and retain available work and evidence; do not claim that partial output is an accepted candidate. This supplies the previously undecided hard-ceiling value in M385820.

The ceiling is per invocation, not a new Job-wide or phase-wide limit. Its enforcement must remain attributable to that invocation and restart-safe; restart/replay must not renew the same invocation's allowance. Existing admitted Job, stage, provider, command and runtime limits are unchanged. K must reconcile the proposed policy with each current deadline layer and identify necessary normative/profile changes before implementation. No live limit update, new reusable profile, deployment or execution is selected by this numeric ruling alone.


## 2026-11-23 — K revised proposal (revision 8, delta) after budget and hard-ceiling rulings

Under M385820/M385821, K wrote PLAN-HISTORY-PROPOSAL-REV8-2026-11-23.md (sha256 da5683cb2462c455fa2f992d3a94390b72a61fb1c36eaaa08a4371505eae3ea4), a delta on revisions 4–7; all earlier files preserved unchanged. Research/design only; nothing executed; no DESIGN edit; no admitted limit changed. Layer inventory (code survey at 6079ad78, three claims re-read by K): Job deadline 9960/21600 and stage deadline 4800/9000 (host sweep: permanent job.expire fence plus cessation orders), provider invocation limit 3600/7200 pinned to the profile (worker kills the provider process), resource-token lifetime 3×900+provider+verification+120 = 7320/10920 and 900 on paths without a lifetime policy (host reclaim stops and removes the container) — all four fire before 21600 s of one invocation today; runtime deadline pin is dormant; no idle/heartbeat kill and no soft-limit state exists. Proposed for Jobs under a new policy profile only: Job and phase limits become budgets (over-budget record, reversible admission hold shared with pause, one owner item of recorded evidence, no cessation); owner disposes extend (recorded grant, admitted limit untouched), drain (becomes owner pause) or stop (the C4 gap); no answer means continue to natural end or ceiling. Ceiling: provider limit set to 21600 via a new profile contract revision, enforced by the worker's existing provider time limit, with token lifetime 25320 s by the unchanged formula as host backstop. No-reset invariant holds today by construction (receipt fence, no container restart, persisted non-renewed token); a new attempt is a new invocation (K's reading). Existing profiles immutable and unchanged. Pause clock re-based: revision 7 option A not approved and its kill-deadline argument no longer applies; boundary remains open as accounting only. Amendment N11 (LIM-5) and a profile shape proposed; slices L1–L4 added. Flagged undetermined, outside scope: analysis execution may hold a 900 s token for a 3600 s provider limit. Next owner question: which clocks are normal budgets (A Job and phase, recommended; B plus expected invocation time; C Job only). Not approved; no coding.


## Budget clocks selected — owner 2026-11-23

Owner selects REV8 §9 A: Job and phase clocks are normal budgets that prompt for owner disposition and hold new admission without terminating existing execution. No separate soft per-invocation expected-time budget is selected. The per-model-invocation hard ceiling remains 21600 seconds. If multiple budgets are exceeded while a decision item is pending, update that item rather than duplicating notifications. Numeric Job/phase budgets, new profile name and adoption scope remain unselected; existing profiles and admitted runs unchanged.

Coordinator review requirement: distinguish worker enforcement of the 6-hour invocation ceiling from the later resource-token backstop. A token with expiry derived from acquisition plus 25320 seconds does not by itself prove cessation at provider-start plus 21600 seconds when the worker hangs. Reconcile the guarantee, stop ordering and positive cessation evidence in the design and focused verification; do not label a later backstop proof of the exact invocation ceiling. This is an evidence/design correction, not authorization for live changes or an invented timeout value.


## 2026-11-23 — K revised proposal (revision 9, delta) after budget-clock selection and ceiling-enforcement review

Under M385823, K wrote PLAN-HISTORY-PROPOSAL-REV9-2026-11-23.md (sha256 b792a5d56aba0ab2a9514a4c4475edd534a19fce9f9c628d26fa95fbc79e19c7), a delta on revisions 4–8; all earlier files preserved unchanged. Research/design only; nothing executed; no DESIGN edit; no limit changed. Correction of revision 8: token expiry (acquisition + 25320 s, whole container, host) is not the invocation ceiling (provider start + 21600 s, direct child, worker); it falls 1020–3720 s after the ceiling and must be reported under its own name. Verified by reading: the worker kills and reaps only the provider's direct child (no process group; code states descendants are not claimed stopped); the timer is the worker's subprocess timeout; the host learns the provider start only from a best-effort once-a-second record it validates but neither stores nor enforces; host attempt stop order is intent, Authority fence, agent cancel, runtime stop, with cessation as separate positive evidence; serve tick 5 s. Proposed: layer W (worker kills the whole provider process group, commits only after it is gone, worker-attributed evidence), layer H (new host ceiling from a once-written journalled invocation origin, acting on the first tick after the ceiling when a later observation still shows the invocation running, no invented margin, stop ordered and cessation confirmed reported separately against the existing 120 s report bound), layer T (token expiry, distinct). Statements permitted per situation tabulated; focused verification listed. L4 promoted from optional; L1 gains a worker-image change needing rebuild and qualification; L4 depends on the C4 attempt-stop gap. Unverified items listed (descendant writes during post-timeout commit; PID 1 signal behaviour; strength of start-report binding). Next owner question: what the ceiling must guarantee when the worker fails — host-enforced as well (A, recommended), worker only (B), host only (C). Not approved; no coding.


## Invocation ceiling enforcement — owner selects A, 2026-11-23

Owner approves REV9 §6 A: worker enforcement plus independent host enforcement of the selected 21600-second invocation ceiling, subject to the coordinator corrections below being addressed in the design and verification. This supersedes any worker-only interpretation of the selected unattended-run safeguard. Existing admitted runs remain unchanged.

Once an attributable invocation start is durably recorded, host enforcement must not depend on receiving a fresh post-deadline worker report. A hung worker may stop publishing entirely; stale/missing updates cannot suppress deadline action. Valid terminal/cessation evidence and concurrent completion must be reconciled without inventing a second ending. Record stop intent, stop order and positive cessation separately; detection/stop latency must be reported honestly, not described as exact instantaneous cessation.

A killed process group alone is not proof that all descendants ceased: descendants may leave the group. K must specify and verify the supported containment/cessation boundary and safe evidence retention before claiming the whole invocation stopped. An unreported start remains an explicit gap: later resource-token expiry is a distinct fallback, not evidence of the invocation ceiling. Resolve the supported behavior and guarantees for this case without guessing a start instant. These are engineering corrections to the selected guarantee, not additional owner choices or a live change authorization.


## 2026-11-23 — K revised proposal (revision 10, delta) after ceiling-enforcement corrections

Under M385825, K wrote PLAN-HISTORY-PROPOSAL-REV10-2026-11-23.md (sha256 5fa969a5d0e5e2f54718586ac05b4ec544cd76c9814045115ab68f331133c505), a delta on revisions 4–9 replacing revision 9 §4; all earlier files preserved unchanged. Research/design only; nothing executed; no DESIGN edit; no limit changed. Corrections made: (1) the host trigger is now absence of valid ending evidence at origin + 21600 s (ended report, exchange terminal, frozen result, or runtime ceased); missing, stale, unreadable or "running" reports suppress nothing; (2) the only authoritative containment boundary is the container (own process namespace, one non-root user, capabilities dropped, no-new-privileges — read in wm/oci.py; Claude image PID 1 is a reaping supervisor with the worker one below — read in worker/dogfood_entry.py); a process group is not one; in-container census evidence (worker-attributed) and engine-confirmed absence (host, authoritative) are reported separately; worker at the ceiling kills the provider, sweeps every other process, takes one census, commits only if clean, otherwise commits nothing and leaves cessation to the container boundary; retention table says when retained work may be read as final; (3) a never-reported start records no origin, is a visible "provider start unknown" state at once, leaves budgets and owner stop available, and ends at token expiry reported under its own name with no ceiling claim. Added: worker obligation to durably publish the start before waiting (else stop the provider); host origin journalled once with bounds; intent before effects, then Authority fence, agent cancel, runtime stop; four recorded instants (ceiling, intent, ordered, ceased); race outcomes arbitrated by existing owners with a late worker answer kept as evidence only; latency stated without claiming instantaneous cessation. Unverified items listed, including the need for one engine-only real-container qualification run, to be separately selected. Next owner question: does drain time count against Job and phase budgets (A yes, clock stops at drained, recommended; B no, clock stops at the pause request). Not approved; no coding.


## Native implementation and independent review roles — owner confirmed 2026-11-23

Owner confirms this is v12 work delivered in bounded approved slices, with native v12 execution selected as the intended pipeline: Codex implements and Claude with explicit Fable selection independently reviews. K finishes the design; codexpc prepares/implements the approved first slice through the selected native workflow. Both implementation and review should run through v12. Verify actual worker provider/model configuration before kickoff; a route/participant name is not proof of provider selection. If Fable is unavailable or limited, report to Slawomir rather than silently substituting Default/Opus or another model.

This selects intended roles/execution approach, not acceptance of the unfinished proposal or an immediate launch. Before dependent coding, approve the bounded slice and pin required normative changes. Coordinate shared-file ownership with W385695; no change to its current running Job. No specific Codex model override is selected here; verify and disclose the supported configuration in the kickoff packet rather than inventing one.


## Drain-time budget accounting — owner selects A, 2026-11-23

Owner approves REV10 §8 A: time spent draining counts against the Job and phase budgets. Pause request blocks new admissions but does not suspend those clocks while admitted execution finishes and settles. Once the drain boundary is reached, the Job is paused and budget clocks stop. Explicit resume continues the remaining budget, without resetting admitted limits; suspended time is recorded separately. A normal budget reached during drain raises/updates the owner decision item and does not kill running work under the new policy. The 21600-second invocation ceiling and resource-token lifetime are never suspended.

Use distinct user-facing states: draining while work settles, paused after settlement. Do not call active draining already paused or imply clocks stopped at the request. This resolves the previously pending clock boundary in REV7/REV8/REV10. Existing-profile Jobs and current admitted execution retain their selected semantics; rollout/adoption and compatibility are separate pending design items. No live pause or clock change authorized.


## 2026-11-23 — K revised proposal (revision 11, delta) after drain-accounting and role rulings

Under M385828 and M385827, K wrote PLAN-HISTORY-PROPOSAL-REV11-2026-11-23.md (sha256 296683551f2907caec4231e2de0cab119ab3ee6d085dd3b56288fa0916dc8adf), a delta on revisions 4–10; all earlier files preserved unchanged. Research/design only; nothing executed or launched; no DESIGN edit. Settled into the design: drain time counts; Job and phase clocks are suspended only from the recorded drain boundary to the recorded resume; resume continues the remaining budget; a budget reached while draining raises the owner item and stops nothing; ceiling and token never suspended; human states draining (pause request, no recorded boundary) and paused (boundary recorded) are distinct and derived from the existing three records; N10 wording closed; acceptance cases added. Role check by source search at 6079ad78 (not a run, not the kickoff verification): v12/worker has no Codex adapter or image (Codex exists only as the ping-pong spike), so native Codex implementation is not supported today; the ordinary Claude invocation passes no --model, and explicit model with a recorded reported model exists only on the provider-context path, so "explicit Fable" is not evidenced on the ordinary review path. No substitution proposed. Next owner question: how to deliver the first slice given the missing native Codex worker — A slice A1 through the current direct workflow with the native pipeline as separate Work (recommended), B build the native pipeline first, C native now on the existing Claude worker. Reading-order table for the eleven files added; consolidated document offered, not produced. Not approved; no coding.


## First-slice delivery exception and consolidation — owner selects A, 2026-11-23

Owner approves REV11 §5 A: first approved Plan/History slice A1 is implemented directly by codexpc with independent exact-byte review by K using Fable. This explicitly supersedes the native-first requirement for this slice only; no silent provider substitution. Separate W385830 (work/records/2026/11/finding-v12-native-provider-selection) delivers native Codex worker support and explicit Claude model selection/observed-model evidence. Later slices use the qualified native pipeline when available. Provider prerequisite research and delivery remain bounded separately; no actual native launch or new credentials/profile selected here.

Owner also approves one consolidated current design. K must create a self-contained current proposal reflecting all rulings, unresolved questions and finite slices, with prior proposals unchanged as history. Consolidation should expose remaining blockers specific to A1 so unrelated later decisions do not block useful first-slice delivery. Coding still follows current proposal/acceptance review and required normative pinning; this is not blanket approval of all proposal internals or claims. Existing W385695 execution is unchanged.


## 2026-11-23 — K consolidated current design and proposed A1 contract

Under M385831, K wrote PLAN-HISTORY-DESIGN-CURRENT-2026-11-23.md (sha256 23f2712b42135ca05eef0513c7712f44cd7a07e4c028017e8b76a83705d3727a), one self-contained current design marking each part Settled, Proposed or Open, and A1-CONTRACT-PROPOSED-2026-11-23.md (sha256 0822f906ac2da1f495e9b55bfbdf25af60abbfc2b7c68cc4287955d604b6d492). The eleven earlier proposal files are preserved unchanged; their hashes are in evidence/plan-history-385806/proposal-history.sha256. Research/design only; nothing executed; no DESIGN edit. A1 is presentation-only on today's job-status/9 snapshot: a shared pure Plan view; an episode row counts as an attempt only with published admission evidence (allocation row, or for the live episode a receipt, runtime or exchange, or a recorded ending); positions for phases; a progress ladder for the live attempt that never calls an earlier rung started or running; earlier attempts listed; the "open episodes" summary replaced; awaiting-answer and answered recognised. Six defects it removes are cited to code at 6079ad78 (one inferred, not reproduced). Out of scope: src/, worker/, publisher, schemas, worker_visibility, History, revisions, pause, budgets. Decisions that block A1: only the display words (contract §3.3/§7) and a narrow OBS-2 clarification (contract §8, the A1-sized part of N7). All other open decisions are assigned to later slices in the consolidated design §17. Not approved; no coding.


## A1 uncertainty wording — owner selected 2026-11-23

Owner selects the word "unknown" when available snapshot evidence cannot establish admission. This replaces proposed "admission not established"; no playful alternative selected. Missing evidence must not be rendered as proof of never admitted or never started. This selection answers the uncertainty-word choice only, not blanket approval of the A1 contract, other proposed display changes or normative wording.

Coordinator A1 review corrections for the next contract: an episode ending alone does not prove admission; an arbitrary receipt (including refused admission) does not prove successful admission; canonical status does not make absent historical evidence complete; activity or frozen output must not imply a model ran without attributable provider evidence. Distinguish runtime started from provider started. Failure versus stop wording and exact OBS-2 text remain proposed until approved. Correct evidence predicates before coding.


## 2026-11-23 — K A1 contract revision 2 after review corrections

Under M385833, K wrote A1-CONTRACT-PROPOSED-REV2-2026-11-23.md (sha256 5acb761583ebf29ef0aadfb166adf0c47ac282ddc8f41ec0762f3e50f62bf4a5); the first contract is preserved unchanged. Research/design only; nothing executed; no DESIGN edit. Predicates corrected: admission has three answers — admitted only from an allocation row, or for the live episode a committed performed/adopted admit receipt or a claim receipt with result claimed; not admitted only from a positive owner-published fact (in job-status/9 only the cancellation target state retired-before-admission); otherwise unknown. Removed as evidence: a recorded ending, a refused receipt, a claim receipt with an ending result, row existence, opened_at, stage state, absence of members, canonical true. A held phase with nothing published now reads unknown in the duration column, not "not started". Progress steps each require their own evidence; a runtime id is shown as "runtime recorded" with the published value and never as started; "provider started" only from the validated invocation record; activity and published artifacts are shown as observations outside the ladder and never as proof a provider or model ran; A1 never states that a model ran. Acceptance rewritten as 24 behaviours. Proposed, pending owner: position words; failed versus stopped (stopped only when the snapshot publishes a stop of that attempt); revised OBS-2 clarification text. Not approved; no coding.


## A1 position words approved — owner 2026-11-23

Owner approves A1 REV2 position words: planned, ready, admitted, in progress, waiting for an answer, answered — held, changes requested, done. Missing duration evidence is unknown. Preserve separation of known plan position from uncertain execution evidence: planned — waiting on a gate may coexist with admission/duration unknown; do not replace the whole known phase position with unknown.

This answers position-word decision 1 only. Exact mapping must remain evidence-consistent: a stage-state label alone must not contradict the separate admission evidence rule. Failed/stopped wording and the final OBS-2 clarification remain pending approval after technical correction.

Coordinator corrections: a stop order or ending-in-progress is not confirmed cessation; proposed display is stopping until cessation is positively recorded, then stopped. The normative execution rule must cover deterministic non-provider phases (publication/integration/etc.); absence of provider-start evidence cannot imply their execution never started. Keep runtime, execution and provider start distinct and attributable. K should correct the contract and present the remaining two decisions without treating this entry as coding approval.


## 2026-11-23 — K A1 contract revision 3 (delta) after M385835

Under M385835, K wrote A1-CONTRACT-PROPOSED-REV3-2026-11-23.md (sha256 197718ad8f2a4f09e616b93a7861e6b53d61a1c7b0cc81316a5464d2418ac5e6), a delta on contract revision 2; both earlier contracts preserved unchanged. Research/design only; nothing executed; no DESIGN edit. Corrections: (1) plan position (planned, ready — from state and gates) and execution position (admitted … done, failed/stop words) are separate statements; execution words are printed only when the live row's admission answer is admitted, otherwise "unknown (reported state: X)", so a raw stage state never bypasses the admission predicate; (2) an order is not a stop: stopping for requested/ordered targets (pending, awaiting-offer-lapse, ordered, order-failed, ending-in-progress, held-unknown) quoting the published target state and overlaying the execution position; stopped only on positively recorded cessation (target ceased, or a recorded cessation outcome); ended-before-request and retired-before-admission are not stops; fenced-unstarted wording put to the owner; (3) execution started (exchange receipt accepted) is distinct from provider started (validated invocation record), so deterministic phases with no provider are reported from execution evidence and nothing is printed about a provider when no invocation record exists; duration labels keep their provider-invocation meaning and are unknown otherwise. Acceptance items replaced accordingly. OBS-2 text redrafted. Remaining owner decisions, exactly two: failure/stop wording including fenced-unstarted; exact OBS-2 text. A final single self-contained A1 contract will follow those answers. Not approved; no coding.


## A1 failure and stop labels — owner approved 2026-11-23

Owner approves: failed for exceptional execution ending; stopping when a stop is requested or ordered but cessation not confirmed; stopped only on positively confirmed cessation; cancelled before start for an attempt fenced before execution began. The last label describes the attempt, not cancellation of the whole Job. Preserve source reasons and bind stop evidence to the exact attempt; an old attempt's stop must not label a later attempt stopped.

This resolves A1 REV3 decision 1, selecting cancelled before start instead of either proposed fenced wording. The final OBS-2 text still needs approval after correction. Coordinator engineering correction: exchange.receipt.accepted_at proves command acceptance, not necessarily execution start. Keep command accepted as its own fact; show execution started only from separate attributable execution-start evidence. If that evidence is absent, preserve uncertainty rather than renaming acceptance. No coding or live operations selected by this vocabulary approval.


## 2026-11-23 — K final proposed A1 contract (single file) after M385837

Under M385837, K wrote A1-CONTRACT-FINAL-PROPOSED-2026-11-23.md (sha256 039e27e89238b5881f3b474f49df3944e8c6d7b3c428c8af7f3af96914ed8e2e), one self-contained A1 contract replacing the three earlier contract files, which are preserved unchanged. Research/design only; nothing executed; no DESIGN edit. Folded in: the approved words (unknown; eight position words; failed, stopping, stopped, cancelled before start); binding of every fact to the exact attempt (allocation by episode and assignment id, receipt by episode, cancellation target by attempt id and episode, diagnostics and activity by attempt id, invocation by the existing binding checks), so an earlier attempt's stop never labels a later one. Correction made: exchange.receipt.accepted_at is reported as "command accepted (reported)" and is not execution start; "execution started" requires an attributable fact for the exact attempt, and in job-status/9 the only one is a validated provider invocation record; the worker's per-operation "dispatched" state is published without instant or attempt id and stays "reported", supporting no start claim (read at v12/worker/baton_worker.py:2500-2520). Consequence stated: a deterministic phase shows no start claim and unknown duration in this snapshot, and is never reported as not started; publishing an attributable execution-start fact is a later slice. Acceptance is 35 behaviours. One approval remains: the exact OBS-2 clarification text in contract §9. Not approved; no coding.


## A1 contract and OBS-2 approved — owner 2026-11-23

Owner approves A1-CONTRACT-FINAL-PROPOSED-2026-11-23.md §9 as written and authorizes pinning in DESIGN and assigning bounded A1 implementation to codexpc. Final contract SHA256 039e27e89238b5881f3b474f49df3944e8c6d7b3c428c8af7f3af96914ed8e2e. The file is preserved unchanged despite its historical proposed title; this entry records approval. Exact quoted §9 text is now pinned under OBS-2 in v12/DESIGN.md. Direct implementation in isolated candidate, independent exact-byte K/Fable review, human Git ownership. No broader revision/pause/budget/history implementation or live changes selected. Prior awaiting-approval status is superseded for A1 only.

## 2026-11-25 — Owner ruling after the A1 implementation hold

Slawomir approved validating Codex launch facts from a small record bound to the exact attempt. Keep provider stdout for diagnostics. Its length must not prevent review of the candidate files. Report the configured model and leave actual contributors unknown. Claude judges the artifacts. The held A1 run did not establish independent review or successful native handoff.

## 2026-11-25 — Operator headline when progress depends on the owner

Slawomir confirmed that an operator reads “IN PROGRESS” as agents actively working. When the Job is held for him and forward progress depends on his decision, the headline must surface that it is waiting for him, with the reason directly below. The A1 retained snapshot is a field example: the provider ended, implementation was held on missing attribution, and review was waiting. Staleness still qualifies the observation. Exact display words and mixed cases with other phases actively executing were not decided.

## 2026-11-25 — Owner decision headline wording selected

Slawomir selected DECISION NEEDED for the Job headline when forward progress depends on his decision. Put the reason immediately below it. BLOCKED describes a phase waiting on a dependency. This settles the wording left open above; the mixed case with other phases still executing remains undecided.

## 2026-11-25 — Job headline priority across phases

Slawomir ruled that the Job headline and phase rows are displayed separately. Each phase shows its own state. Across mixed phase states, any failed phase gives the Job the FAILED headline. Otherwise any phase pending an owner decision gives the Job the DECISION NEEDED headline, including while another phase is running. A higher-priority headline does not hide lower-priority phase states. Priorities below these two remain to be settled.

## 2026-11-25 — Active phase priority

Slawomir confirmed the third Job headline priority: if no phase has failed or is pending a decision and at least one phase is working, show IN PROGRESS. Other phases may be blocked on dependencies. Each phase continues to show its own state.

## 2026-11-25 — Ready work awaiting a worker

Slawomir approved QUEUED as the Job headline when no phase has failed, needs an owner decision, or is working, and at least one phase is ready and waiting for a worker. A downstream phase blocked on that ready phase still displays its own dependency.

## 2026-11-25 — Job blocked on external dependencies

Slawomir approved BLOCKED for the Job when at least one phase is unfinished, every unfinished phase is waiting on an external dependency, and no higher-priority headline applies. Show the dependency on each affected phase row.

## 2026-11-25 — All phases done, Job outcome pending

Slawomir approved FINALIZING when all phases are done, the final Job outcome is pending, and Baton explicitly reports that finalization is underway. If the snapshot only establishes that the phases are done, show UNKNOWN for the Job and explain that the final outcome has not been recorded. Keep the phase rows visible as done.

## 2026-11-25 — Stopped attempt awaiting owner recovery decision

Slawomir approved showing STOPPED on the affected phase after cessation is recorded. When the Job remains open for recovery and Baton records that it is waiting for the owner to choose what happens next, show DECISION NEEDED at Job level, subject to the previously approved FAILED priority. A stop alone does not establish that an owner decision is pending.

## 2026-11-25 — M386272 U3: admitted phase before execution

Slawomir approved ADMITTED as the Job headline when admission is the furthest confirmed progress. Preserve the phase detail (offered, claimed, starting or waiting). A working phase yields IN PROGRESS; FAILED and DECISION NEEDED retain priority. Cover the interval on status, monitor list and monitor detail.

## 2026-11-25 — M386272 U1: downstream phases behind an external dependency

Slawomir confirmed BLOCKED when all remaining work is held up by an external dependency, including a phase that waits indirectly through another phase. This clarifies the earlier all-unfinished-phases rule: the wait may be transitive. Each phase still names its immediate dependency.

## 2026-11-25 — M386272 U2: cancellation requested while work continues

Slawomir approved CANCELLATION REQUESTED for a recorded Job cancellation request, below FAILED and DECISION NEEDED and above IN PROGRESS, ADMITTED and QUEUED. Each phase row continues to show its evidenced state. A running phase can still read RUNNING while cancellation is pending. The request alone does not establish cessation.

## 2026-11-25 — Owner-paced Jobs: MANUAL mode

Slawomir selected MANUAL as a Job mode. The operator can explicitly start a ready phase, such as a research assignment. That phase can finish and its findings are retained. Baton waits for the operator to select the next phase. Show the mode alongside the Job status both during execution and between assignments. Keep a manual Job visible as an outstanding to-do between assignments. Routine waiting for the next assignment does not establish a DECISION NEEDED condition. AWAITING ASSIGNMENT is proposed display wording. This is a separate product requirement; the current headline correction does not establish scheduler support for it.

## 2026-11-25 — Concurrent assignments in MANUAL mode

Slawomir approved starting a second independent, ready phase while an already selected phase is running. Each phase needs its own explicit operator selection. Declared dependencies still apply, and completion of either phase does not authorize a successor to start.

## 2026-11-25 — Explicit closure of MANUAL Jobs

Slawomir confirmed that only his explicit close decision closes a MANUAL Job. Each phase shows its own finished state as soon as completion is recorded. Even when every planned phase is done, the Job stays open and visible on his to-do list so he can inspect the results, add more work, or close it.

## 2026-11-25 — MANUAL Job wall-time budget (M386287)

Slawomir approved counting elapsed time while at least one explicitly selected phase is outstanding. The interval starts when Baton accepts the phase start, including subsequent capacity waits, and ends when the last selected phase settles. Count overlapping intervals once. Waiting solely for the owner consumes no Job budget. Individual phase, provider and verification limits still apply. Calendar age remains distinct from consumed budget.

## 2026-11-26 — All phases complete, with the matching review verdict

Owner decision, Slawomir: "When every phase of an ordinary Job is complete, show ALL PHASES COMPLETE. If a durable review verdict matches this Job's review attempt and candidate checkpoint, show that verdict alongside it. Keep Job closure explicit and preserve the existing MANUAL owner-close behavior." Implement it once in the shared read API, so that status, monitor and TUI agree, including with the manager stopped. M386415 is the regression case: it reached a recorded accepted verdict while its headline read UNKNOWN. A missing verdict, or a verdict for another checkpoint, must not produce REVIEW ACCEPTED.

This supersedes the 2026-11-25 rule "All phases done, Job outcome pending" for ordinary Jobs: all phases done is no longer UNKNOWN. It still records no final Job outcome and no finalization. MANUAL open (AWAITING ASSIGNMENT) and MANUAL closed (CLOSED) are unchanged. DESIGN §15 (the Job headline paragraph) has been updated to match.

## 2026-11-26 — M386422: READY FOR INTEGRATION and DONE from the owner's integration receipt

Owner-approved amendment (M386422, T385263): "For an ordinary implementation → review delivery, show READY FOR INTEGRATION when all required phases have finished, the exact current retained and importable candidate has a matching accepted verdict, and no blocking hold remains. Keep ALL PHASES COMPLETE as the fallback when only completion is established. After integration let the owner record the existing target commit against that specific Job and accepted candidate through the shared API and CLI. Persist the receipt, make an identical retry idempotent, refuse conflicting receipts or a mismatched candidate, and show DONE from that receipt across status, monitor and TUI, also with services stopped. Preserve MANUAL closure."

M386415 is the field case. Its accepted candidate 340f8674 and main commit 6540775d have the same tree, 35686824a2f560f9c20e80d6905873dd0c89c41e.

The owner's earlier request in this session, to extend `close-job` to ordinary report-and-hold Jobs with an owner-close receipt and DONE, is folded into this amendment. The integration receipt is the ordinary Job's explicit owner closure.

Implementation choices, recorded for review:
- "Retained and importable" is the product's existing integration eligibility, `review_cycles.integration_checkpoint`.
- In this first form, a target commit whose tree differs from the candidate's is refused rather than recorded.
