# Owner Work guidance in worker inboxes

The manager publishes authenticated owner posts from every thread on the Work
named by a Job's stages into that Job's existing inbox journal. A post made before
nomination remains available to the Work's later Jobs and all their attempts.
The Authority's `work_discussion` API contains owner-authenticated posts;
`work_messages` contains worker requests/replies and is not a source of Work
rulings. The worker receives only projected text and attribution, never an
Authority connection, owner capability or scheduling permission.

Work posts are delivered as `main.ruling` entries with `body.text`, an empty
`body.supersedes` list, and an explicit `origin` object containing
`kind: work-thread`, the canonical `work_id`, and the thread name. The author is
preserved. Their message IDs use a `work.post:` namespace derived from the Work
and immutable post operation identity. Existing Job main entries retain their
wire shape; their `main.*` kinds identify their source. This is owner guidance,
not an automatic targeted answer, phase start or continuation.

All authenticated Work posts are available through both `--after` and
`--rulings`, so a standing instruction written with `job thread post J` is not lost at a
phase boundary. Work posts have no structured supersession API: they remain
active history, and workers must apply explicit owner replacements or escalate
conflicting instructions. The delivery layer does not infer replacements from
prose. Job ruling replacement/withdrawal semantics are unchanged.

Ordering is first inbox publication, not a merge of clocks from two stores.
Each read observes main entries in their existing display order followed by
Work posts in Authority sequence order. Previously published identities replay
their original Job-local sequences. New publications always receive a higher
sequence, including posts discovered after another source has already been read.
Cursors may have gaps. Paging and acknowledgment use the same journal as before.

Phase-start pages remain frozen per attempt. The normal exchange tick publishes
later posts to running attempts, and subsequent attempts see retained guidance.
The worker's read-only helper accepts the closed Work origin object and uses the
same bounded pages (128 entries, 65536 bytes), ruling history and handling checks.
A single Work post whose escaped projection cannot fit the existing byte bound
refuses explicitly rather than returning an empty page that pretends catch-up is
complete. This can occur for unusually escape-heavy text even within the Work
API's 16384 UTF-8-byte input limit; it requires a shorter owner post rather than
silently truncating an instruction. No larger exchange limit is introduced.

`sh v12/python/verify-work-thread-delivery.sh` selects exact deterministic test
IDs for real stores, phase-start delivery, multiple Jobs/attempts, Work isolation,
non-owner exclusion, combined paging/replay/restart, byte bounds and same-turn
provider-boundary delivery. It also covers unchanged main-thread, ruling and
catch-up behavior. No live provider, engine or deployment is exercised.
