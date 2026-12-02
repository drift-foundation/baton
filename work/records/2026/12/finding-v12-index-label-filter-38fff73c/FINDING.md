# Index label identity

On 2026-12-01 the owner confirmed that labels are unique and case-insensitive. The same label can apply to many items. On one item, case variants identify a single label and match the same filter.

Protected label names are reserved across case variants. User label creation, assignment, and removal must respect that reservation. Only the governing Baton operation or state transition controls a protected label. Users may reference protected labels in filters.

Acceptance examples: assigning Bug and bug yields one label on the Job. +BUG matches that label. Creating or assigning done or DoNe as a custom label is refused, while +done matches the computed DONE label. Filtering with -archived does not mutate the Job.
