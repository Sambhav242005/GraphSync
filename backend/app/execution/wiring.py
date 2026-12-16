"""Explicit wiring of concrete services, kept out of the API and shared modules.

Lead wiring in ``main.py``::

    from .execution.wiring import build_execution_service
    app.state.execution_factory = lambda project_id: build_execution_service(database, project_id)

No provider process is started until ``dispatch`` is called with a real adapter.
"""

from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from app.capabilities import CapabilityGateway
from app.db import Database
from app.scheduler import Scheduler
from app.workspace.merge import MergeQueue
from app.workspace.service import WorkspaceService

from .adapter import CodexAdapter
from .dispatcher import Dispatcher
from .gating import MergeGate
from .runner import IsolatedTestRunner, LocalCommandTransport
from .service import ExecutionService
from .transport import DatabaseWorktreeResolver, LocalWorkerTransport


def _now() -> datetime:
    return datetime.now(timezone.utc)


def build_execution_service(
    database: Database, project_id: UUID, *, managed_root: Path | None = None,
    worker_transport=None, command_transport=None, clock=_now,
) -> ExecutionService:
    """Construct one project-scoped execution service from trusted local services."""
    root = (managed_root or database.path.parent / "workspaces").resolve()
    scheduler = Scheduler(database)
    workspace = WorkspaceService(database, project_id, root)
    resolver = DatabaseWorktreeResolver(database, project_id, managed_root=root)
    gateway = CapabilityGateway(database, clock=clock)
    adapter = CodexAdapter(
        worker_transport or LocalWorkerTransport(), worktree_path=resolver, clock=clock,
    )
    runner = IsolatedTestRunner(
        database, command_transport or LocalCommandTransport(), resolver, clock=clock,
    )
    dispatcher = Dispatcher(
        database, scheduler, workspace, gateway, adapter, resolver, clock=clock,
    )
    # Publication remains limited to factory-owned integration refs by the merge
    # service; a human checkout needs the explicit approval workflow.
    merge = MergeQueue(database, project_id, root)
    gate = MergeGate(database, scheduler, merge, clock=clock)
    return ExecutionService(database, scheduler, dispatcher, runner, gate)
