# Job main-thread inbox

In the instance TUI, select a Job, press Enter for detail, then `i` for its
main inbox. Up/Down, Page Up/Page Down and Home/End scroll the full conversation;
Escape returns to the selected phase detail. `r` refreshes and `q` quits.
The periodic background refresh continues while the inbox is open.

Messages follow the canonical main-thread order and show recorded author,
time, kind, message ID and phase when recorded. Question/reply references link
both ways by message number and stable ID. An escalated unanswered question
shows **OWNER DECISION REQUIRED**; requests awaiting review, answered questions
and routine notes are labelled separately. Standing rulings show their canonical
active, superseded or withdrawn status and replacement references. Structured
bodies include their evidence and continuation fields. Text wraps without
ellipsis; blank paragraphs are preserved and terminal control bytes are escaped.

This is a read-only view. Opening or refreshing it does not acknowledge delivery,
answer a question, resume work or record an inbox cursor. Use the existing
`thread` CLI commands to post notes, rulings or targeted answers. Message bodies
are read only for the selected Job and are absent from the all-Jobs snapshot.
A status-file-only TUI has no thread store access and reports the inbox as
unavailable; use the instance TUI to read conversations. A failed thread read
shows its error, never an empty-thread success or another Job's conversation.
