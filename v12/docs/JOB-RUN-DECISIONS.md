# 01L Job and Run decisions

Specification proposal for owner approval, 2026-12-11. Revalidated against
`58c2f95c089bc522f1090dce0dbf6733074dacf9`. Source: the owner decisions delivered
in native Work 01L's execution contract (including the December 11 approved
plan); no live authority/store inspection or implementation is claimed.
Normative text and follow-up acceptance: [DESIGN](DESIGN.md#3-jobs-runs-identities-and-agents)
and [decomposition](DESIGN.md#21-01l-implementation-decomposition-and-acceptance).

| Date | Owner ruling and its disposition here |
| --- | --- |
| 2026-12-09 | One backlog item, many lifetime runs, one acting; parked means zero runs. Ordinary start remains single-winner and crash-replay stable. Separate owner replace-run compares the expected current Run, records during Scheduler outage/drain, waits for old writer/publication exclusion and accounted integration before dispatch. Pinned as ID-1 and JR-1–JR-3. |
| 2026-12-09 | Clarification stays in the attempt chain; failed run with unchanged objective/acceptance gets a fresh Run on the same item with predecessor, original review base and retained head. Changed success criteria require a successor item and an owner decision on dependent edges. Fresh reviewer allowed under independence, with prior rounds and decisions visible. Pinned as JR-4–JR-6. |
| 2026-12-09 | Preserve all Work IDs, Job UUIDs and receipts; retain ordered selections/current acting Run and the Run whose DONE satisfied the item; dependencies stay item-addressed. Pinned as DB-8/JR-6. |
| 2026-12-09 | Rename Work to Job and Job to Run; say “job runs,” reserve “instance” for deployment. Presentation, labels, verbs, docs and UI change; identities never change meaning. Pinned as ID-1 and section 15. Historical code/wire identifiers and citation paths retain exact spelling. |
| 2026-12-09; reaffirmed 2026-12-11 | Archive is Job-wide, reversible CLI visibility, only closed Jobs with every Run ended. Hide the Job and all runs; preserve history/receipts. Per-Run archive is at most detail-view presentation. This explicitly supersedes the earlier December 9 brief's per-run archive sentence and the November 30/December 6 per-Run visibility model. Pinned as OBS-J2. |
| 2026-12-09; included in 2026-12-11 acceptance | Closed Job headlines are DONE, SATISFIED, CANCELLED, REJECTED or UNSATISFIED until archive. Users think in Jobs; create/schedule, status, mark done, close and archive/restore take stable Job display IDs; runs belong in detail/recovery. Pinned as OBS-J1 and CLI inventory; no invented canonical DONE for SATISFIED. |
| 2026-12-09 | Inventory commands by noun and ID and realign CLI. Old flags/verbs need no compatibility; data and receipt compatibility are mandatory. Include host nominate/rollout scripts. Section 15 covers every installed leaf and names the unavailable host callers for follow-up. |
| 2026-12-11 approved plan | Deliver a spec, not implementation; owner approves exact design before code. Include model/store/monitor/archive/user/CLI rules, worked 00H with e91df7bc and second Run, and independently reviewable file-owned slices. Section 21 chooses sequencing (not absorption) for existing 00Q/01F/015, reusing delivered 016/018. No canonical backlog mutation is claimed. |
| 2026-12-09 testing approach; 2026-12-11 gate contract | Final-candidate focused gate and touched test modules only; static review with targeted reproductions, recorded worker gate counts, no routine rerun. Plain python3 -B gate, exact IDs, retained log/ledger/source identity. No test modules are changed. |
| 2026-12-10 testing policy; 2026-12-11 assignment | No whole logical group or unrelated slow end-to-end class in implementation/review. Read inbox/rulings at phase start, each turn end and before return; apply or explain each entry. This proposal records the required bounded catch-up attachment. |

The specification's operation spelling, explicit selected/acting split and slice
allocation are design elaborations submitted for review under these rulings;
they are not additional historical owner messages. The archive supersession is
explicit, so the earlier contrary sentence is history rather than an active
conflict. Unknown 00Q/01F/015 record contents are not fabricated here.
