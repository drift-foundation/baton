# Dependency display on the Job index

Owner clarification, 2026-12-01. Keep the compact index to one row per Job. Follow the v11 index limit of one deterministic open prerequisite. For v12, append an ellipsis (…) when more open prerequisites exist. A single open prerequisite has no overflow marker. A satisfied prerequisite does not count toward hidden blockers. In detail show every prerequisite with its status, including satisfied ones. Zero open prerequisites leaves the dependency-blocker cue empty. Verify zero, one and multiple open prerequisites, including a mix of open and satisfied.
