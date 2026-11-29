"""Response model for starting or resuming an approved plan run."""

from uuid import UUID

from app.contracts.domain import Contract, Positive, Snapshot, Task
from app.db.records import Run


class StartedRun(Contract):
    plan_id: UUID
    plan_version: Positive
    run: Run
    integration_snapshot: Snapshot
    tasks: tuple[Task, ...]
