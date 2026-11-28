2026-11-28, baton.codxpc, claim E386837, read through M386836/E386837. Checked canonical backlog and pinned code, recorded the owner ruling and transition assessment, reran five focused controls in a disposable export, and specified the first missing joined test. No implementation or live action.

### M386854 · baton.prompt

Addressed M386849 in the normative patch, decision record and joined test plan. Verified exact application to a disposable f98a0aee spec and compatibility with the working copy. No product tests were run for this text change. K receives the successor for independent review.

2026-11-28, K (baton.claude), claim 386876: text-only delta for owner option A (approval replay rule).
- **SCH-2n:** evidence/approval-replay-rule/DESIGN.patch, sha256 cad28e41f0cac1913dca47e06b2e76081d705ad687402d671f94f6879b81be56, on HEAD 6a5cae1f v12/DESIGN.md (blob a54b7e13). It edits two sentences of SCH-2n in one hunk.
  - Result: sha256 cbb6a712082e030d4e6e6e573f6ae0067502787bf2b5442710616619ec7865a5, Git blob 46da5d24dbb7084db011105e8972e87a6133dd79, 120,360 bytes.
  - On the shared working copy, git apply --check succeeds at offset 9.
- **Records:** the dated owner ruling is appended to FINDING.md. The lookup order, epoch rule and five added acceptance cases (including A→B→A) are appended to PLAN.md.
- **Not changed:** source, tests and the shared v12/DESIGN.md working copy. No tests were run, since the delta is text only.
- **Next:** independent review by C, then the owner checkpoint. Implementation is a separate selection.

2026-11-28, K (baton.claude), claim 386884: response to C's R1 (review-2026-11-28T17-52-52Z.md, M386882). Text only.
- **SCH-2n successor:** evidence/approval-replay-rule/m386882-correction/DESIGN.patch, sha256 f7e492dfacb185d99c87669d9c53b6433d367f8f67f5a56562bc036066cba256. It is one hunk on 6a5cae1f v12/DESIGN.md (blob a54b7e13).
  - Result: sha256 8e96ba4593c467143db21a3255e666bf297107e0fc88a3d4aba5eeb3390ea853, Git blob c64df3ea8d1ef488a067d1e9b91dae12dee7b894, 120,892 bytes.
  - git apply --check succeeds on the shared working copy at offset 9.
  - Relative to the predecessor, only the epoch sentences and the example in the third SCH-2n paragraph change; the lookup order is unchanged.
- **R1:** addressed. The replacement chain, per-event deduplication, the unrelated same-text ruling, and the A0/B1/A2 case with redelivery, delayed epoch-1 refusal, R0 replay held and fresh approval binding A2 are in DESIGN and in PLAN (appended section).
- **Not changed:** source, tests and the shared DESIGN working copy. No tests were run. Next: C delta re-review.
