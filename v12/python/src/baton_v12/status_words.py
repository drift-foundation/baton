"""Status words shared by the Job manager, the owner commands and the dependency-free status readers.

Imports nothing, so `tools.job_observation` (the model that shows the word) and the manager package (which names
it in a refusal) read the one spelling.
"""

# 0AM (owner 2026-12-24): an accepted, importable candidate awaiting the owner's integration (formerly READY FOR
# INTEGRATION) -- the one long status word, compact; its detail (the candidate and the command) is the model's.
INTEGRATE = "INTEGRATE"
