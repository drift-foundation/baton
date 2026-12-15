# Three-character Work index

The TUI index has one physical row for each visible Work: its durable
three-character reference, stored title, right-aligned `project | team`, and
short status. Titles are not decorated with a Job UUID or rewritten when they
start with “Work”. Space and punctuation are retained; a title wider than its
column is ellipsized. Full titles, canonical Work IDs, Job UUIDs, status reasons
and prerequisites remain in scrollable detail. Search uses the stored name,
canonical ID, three-character reference and retained capture alias, including
after nomination. Selection and filters still use full identities.

References use uppercase base-36 (`000` through `ZZZ`), allocated inside the
Work creation transaction. They are instance-local operator references, not
canonical namespace IDs. All issued references remain reserved, including
archived Works. The 46,656-reference space fails explicitly and transactionally
on exhaustion; it never extends an ID, renames an issued reference or reuses
one belonging to another Work.

## Existing instances

Install the new runtime using the normal stopped-instance runtime upgrade.
Before reading the existing backlog, the authenticated installed owner can run:

```sh
baton-v12-stack admin upgrade-display-ids --instance /absolute/path/instance.json
```

This is an explicit write to the selected instance. It opens the authority
through its normal writable schema path and returns every Work's canonical ID
and three-character reference. Repeating it returns the same assignments. The
same additive upgrade also runs on the next ordinary writable authority open.
No Job execution, nomination, lifecycle change or historical receipt rewrite
is performed by this upgrade. No live instance was changed during verification.

The transaction first reserves all existing references, then assigns missing
references in canonical Work-ID order. Already issued three-character IDs are
kept. Longer `work_display` values remain exact-match lookup aliases; a separate
`work_short_id` relation owns the index reference. Capture receipts are immutable:
replaying an older capture still returns its original receipt (including a null
or longer historical display ID), while current Work reads expose its new
three-character reference. New captures return the three-character reference
from the outset and keep it through nomination and archive.

Read-only status, publisher and TUI refresh do **not** perform this upgrade.
An old retained export still shows only identities recorded in that export;
the viewer cannot mint durable IDs. Upgrade the store and obtain a fresh
snapshot to display the existing backlog with three-character references.

## Deterministic verification

From the repository root:

```sh
sh v12/python/verify-three-char-work-index.sh
```

This runs accounted tests from the existing `authority` and `tools-pure`
registries. It needs Python and the installed Python dependencies plus Git;
it needs no prepared host environment, Docker, provider, network or live instance.
Prepared-interpreter verification uses `just test-one` for
`tests.authority.test_work_display`, `tests.authority.test_store`,
`tests.tools.test_stable_work_id`, and `tests.tools.test_job_tui`.

The fixture starts with the pre-734 authority schema, captures Works without
display IDs, nominates one, records MANUAL control, closes and archives it, then
adds legacy compact assignments (including issued three-character IDs and
colliding decimal prefixes). It tests upgrade replay, an independent-process
restart, aliases, subsequent capture and nomination, exact historical receipts,
filters, detail and 60/80/200-column frames. Store tests cover transactional
failure and read-only preservation. Publisher verification drives the real
publisher, command dispatcher, manager read API, serialized snapshot and TUI;
only the runtime observation factory and process transport are deterministic
fixtures. No attempt is admitted or engine invoked.

Optional evidence destinations:

- `BATON_THREE_CHAR_SUMMARY`: JSON accounting ledger.
- `BATON_THREE_CHAR_FRAMES`: before-store-upgrade and after-store-upgrade frames
  from the current renderer, using the same fixture.
- `BATON_THREE_CHAR_FIXTURE`: before/after snapshot exports, suitable for
  comparing the base and candidate renderers against the same fixture.

Keep logs, ledger and source identity together. The smoke rejects skips,
fixture errors and tests that were collected but never started.
