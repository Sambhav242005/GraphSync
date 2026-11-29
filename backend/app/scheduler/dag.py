"""Deterministic validation and traversal of project task dependencies."""

from graphlib import CycleError, TopologicalSorter
from uuid import UUID

from app.contracts.domain import Task


class SchedulerError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def ordered_tasks(tasks: dict[UUID, Task]) -> tuple[UUID, ...]:
    """Reject missing and duplicate edges before topological sorting."""
    edges: dict[UUID, tuple[UUID, ...]] = {}
    for task_id, task in sorted(tasks.items()):
        dependencies = task.dependency_ids
        if len(dependencies) != len(set(dependencies)):
            raise SchedulerError("duplicate_dependency", "Task dependencies must be unique")
        if unknown := set(dependencies) - tasks.keys():
            raise SchedulerError("unknown_dependency", f"Unknown dependency {min(unknown)}")
        edges[task_id] = tuple(sorted(dependencies))
    try:
        return tuple(TopologicalSorter(edges).static_order())
    except CycleError as error:
        cycle = " → ".join(map(str, error.args[1]))
        raise SchedulerError("dependency_cycle", f"Task dependencies contain a cycle: {cycle}") from None
