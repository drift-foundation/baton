"""Real disposable catalog/Work binding for admission composition unit tests.

The surrounding unit ports simulate deployment and Work observations. This port
uses the actual Authority journal and transactions, never a fabricated receipt.
Host authentication is exercised separately by test_project_job_binding.
"""
from pathlib import Path
from baton_v12.authority import Authority
from baton_v12.authority.catalog import _Owner
from baton_v12.job_manager import creation

PROJECT = "16deba50-f82b-405a-89b1-874fe829240b"
TEAM = "a8ad3e07-5824-46c5-86a6-3eb14529162b"


class ProjectAdmission:
    def __init__(self, root, authority_uuid):
        self.path = str(Path(root) / "project-authority.sqlite3")
        self.source = str(Path(root))
        self.owner = _Owner(authority_uuid, "fixture.owner", "fixture-owner", 0, (self.source,))
        with Authority.create(self.path, authority_uuid=authority_uuid) as authority:
            authority.register_team(self.owner, TEAM, "Fixture team", operation_id="team")
            authority.register_project(self.owner, PROJECT, "Fixture project", TEAM, self.source, operation_id="project")

    def validate(self, project_uuid):
        with Authority.open(self.path) as authority:
            authority.select_job_project(self.owner, project_uuid, self.source)

    def bind(self, operands):
        with Authority.open(self.path) as authority:
            return authority.create_project_work(self.owner, project_uuid=operands["project_uuid"],
                instance_id=self.source,
                source=self.source, job_id=operands["job_id"], work_id=operands["work_id"],
                request_digest=operands["request_digest"], route="impl", contract="v12-assignment-1",
                labels=operands.get("labels") or (),
                operation_id=creation.work_operation_id(operands["job_id"], operands["work_id"]))
