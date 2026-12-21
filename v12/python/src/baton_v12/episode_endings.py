"""Episode-ending words shared by the Job manager and the dependency-free status readers.

Imports nothing, so `tools.job_observation` can read it without loading the manager package
(08V); `job_manager.documents` re-exports it and keeps the invariants beside its other endings.
"""

CORRECTION_ENDINGS = ("superseded-by-correction",)
