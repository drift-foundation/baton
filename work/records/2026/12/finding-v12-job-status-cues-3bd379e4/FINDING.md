# Status changes and explicit acknowledgement

The owner approved a brief whole-row blink on an observed Job status change and a bold unread indication lasting until explicit acknowledgement. Preserve unread status transitions across TUI restarts per operator and Job, including multiple changes between visits. Show the unread count and make the transitions available in detail. Selection and opening detail do not acknowledge.

From index or detail, r marks read through the latest change displayed for that Job. If a newer change arrives during acknowledgement, it remains unread. Acknowledgement of DECISION NEEDED only records that the operator saw it. R refreshes immediately. Lowercase a cycles archive visibility until label filtering replaces it. Uppercase A archives the selected terminal Job.
