"""Cooperative cancellation for the single local API worker."""

from contextvars import ContextVar
from threading import Event, Lock

from .local import Blocked

_active = {}
_lock = Lock()
_current = ContextVar("repository_stop", default=None)


class Stopped(Exception):
    """Exit the attempt without entering the repair loop."""


def reserve(task):
    with _lock:
        _active[task.project_id, task.id] = (task.version, Event())


def request_stop(task):
    with _lock:
        entry = _active.get((task.project_id, task.id))
        if not entry or entry[0] != task.version:
            raise Blocked("No matching live worker. Refresh the task or recover an interrupted run.")
        entry[1].set()


def status(project, task):
    with _lock:
        entry = _active.get((project, task))
        return "stopping" if entry and entry[1].is_set() else "active" if entry else "absent"


def enter(task):
    with _lock:
        version, stopped = _active[task.project_id, task.id]
        if version != task.version:
            raise Blocked("Worker reservation changed.")
        return _current.set(stopped)


def checkpoint():
    stopped = _current.get()
    if stopped and stopped.is_set():
        raise Stopped()


def finish(task, token):
    """Stop accepting cancellation atomically before saving a checked proposal."""
    with _lock:
        _, stopped = _active.pop((task.project_id, task.id))
    _current.reset(token)
    return stopped.is_set()
