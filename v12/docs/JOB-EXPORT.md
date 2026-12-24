# Job export file

`job export` writes it and `job load` reads it: the release upgrade path
(export, install the new release fresh, load; DESIGN DEP-3a, owner rulings
2026-12-17 and 2026-12-19). The machine-readable schema is
[job-export.schema.json](job-export.schema.json) (JSON Schema 2020-12), beside
this page. This page describes it for anyone writing an importer.

## The file

One UTF-8 JSON object. Every member below is present; no other member is
accepted.

| Member | Meaning |
| --- | --- |
| `schema` | always `baton.v12.job-export` |
| `export_version` | the export schema version, an integer (currently `1`) |
| `app_version` | the producing release's VERSION (a stamp) |
| `source_authority_uuid` | the exporting instance's Authority UUID (a stamp) |
| `exported_at` | the UTC instant of the export (a stamp) |
| `jobs` | every Job of the instance, open, parked, closed and archived, in canonical ID order |

The three stamps are the only instance-specific members. Exporting a loaded
instance again gives the same `jobs`.

## One Job

Every member below is present except `archived_at`, which is optional.

| Member | Meaning |
| --- | --- |
| `job_id` | the canonical ID, `<8 hex>-W<n>`; load keeps it and is idempotent by it |
| `display_id` | the three-character Job ID (`0AB`), kept by load. An importer may write null: the loading instance then assigns one, and a later load of the same file matches whatever was assigned |
| `title`, `objective` | the current title and objective (the latest revision; earlier revisions are not carried). Null when the source recorded none: load refuses that Job until the file supplies one |
| `tier` | the owner's starting cost tier, or null |
| `fit` | the Job's task kind slug, or null |
| `template` | the Job's template as `NAME/N` (`implementation-review/4`, or a team template such as `team-review/1`), or `baton.v12.manual-research/1` for a MANUAL Job: its latest Run's, else the one a load recorded on it. Export writes null for a Job that never had a Run; when an open Job has null, the load it prints carries `--template TEMPLATE` and names those Jobs. There is no default template (owner ruling 2026-12-21). A closed Job needs none (owner ruling 2026-12-23): load accepts null for it and records none. For an open Job, load refuses an entry without the member or with null, naming every such Job and `--template`: `job load --template T` names T (one `template list` names) for every such open Job, or set the member to the template the Job's next Run uses. Load reads `design-code/1` as `design-code/2` (retired), refuses a template the loading instance neither carries nor has installed (install it first with `template add`), and records it on the Job |
| `labels` | the sorted label set |
| `tags` | `[{key, value}]`, sorted by key |
| `prerequisites` | canonical IDs of the Jobs this Job waits for (active edges); each is in the same file |
| `state` | `open` or `closed`. Load makes an open Job parked: no Run is carried |
| `outcome`, `rationale` | set exactly when `state` is `closed`; the outcome is one of `satisfying`, `non-satisfying`, `rejected`, `cancelled`, `satisfied-elsewhere`, and the rationale is the owner's prose only (receipt, candidate and Run identities of the source are not carried) |
| `evidence` | set exactly when the outcome is `satisfied-elsewhere`: `{kind, reference}`, kind `main-commit` (a full commit hash) or `work` (a canonical Job ID). A satisfied-elsewhere closure that cited a Run of the source instance is exported as `satisfying` with its prose, because Runs are not carried |
| `threads` | `[{name, opened_by, opened_at}]`, in opening order |
| `messages` | `[{thread, author, at, body}]`: every message of every thread in one publication order; load keeps the order, authors and times |
| `archived_at` | optional: present only for a Job archived in the source, open or closed (093), the UTC instant of its archive (the latest visibility decision status reads). Load records the Job archived at that instant, through the archive owner; absent or null, the Job loads visible. An archived open Job with a recorded integration in the source (an earlier `job finish` archived it open) is exported closed, `satisfying`, with the prose `job finish` closes it with |

Not carried: Runs and their attempts, evidence, candidates, credentials,
accounts, the worker pool, the model catalog, projects (every loaded Job
belongs to the project `job load` selects) and progress status. Archive
visibility is carried (owner ruling 2026-12-21, superseding the earlier
"not carried"): an archived closed Job loads archived, with its time; a
restored Job loads visible.

## Reading an older instance

`job export` is the one command that reads an instance an earlier release
installed (owner ruling 2026-12-20): run the NEW release's `job export
--instance <old instance.json>` from the unpacked new release. It verifies no
runtime and opens the old stores read-only; it starts, stops, migrates and
writes nothing there. `job export --help` names the store formats it
reads. A store it cannot read is refused, naming why; such an instance is exported by
an importer written against this page.

## Versions and importers

`job load` accepts its own `export_version` only. Any other version is refused,
naming the version found and the version supported; Baton has no built-in
conversion. To move a file between versions, write an importer that reads the
old schema and writes this one, then load its output. A change to any member's
meaning, or a new required member, is a new `export_version`. A new optional
member whose absence means exactly what a file without it meant keeps the
version: every earlier file of the version still loads unchanged (`archived_at`
was added this way). A release that predates such a member refuses a file that
carries it, naming the unknown member. `template` departs from this rule: it
was added as a required member within version 1, because DESIGN's no-default-
template rule (owner 2026-12-21) refuses an entry without one, naming the
member to add, rather than refusing the file's version. A version-1 file
written before it loads its closed Jobs without one (owner ruling 2026-12-23: a
closed Job never runs again) and refuses its open Jobs that way unless `job load
--template T` names theirs; the upgrade path is unaffected, because the NEW
release's `job export` writes the file.

## Loading rules

The whole file is checked before anything is written. New Jobs are recorded in
one Authority transaction under the load's `--request-id`; the same id with the
same file replays the first result. A Job already present with the same content
is left unchanged. A later load never adds a tier, kind or template to an
existing Job: only the load that recorded the Job completes one it did not
finish recording, when that same command is rerun. A Job present with other
content (a tier, kind or template included), or a display ID another Job holds,
refuses the whole load, naming the Job and the fix. Install every team template
the file names (`template add FILE --instance I`) before the load.
