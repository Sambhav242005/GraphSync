"""Execution runtime: worker adapter, dispatcher, check runner and merge gating.

Every external effect is injected. Nothing in this package launches a provider or a
host shell unless a caller explicitly constructs the local process transport.
"""

from .adapter import AsyncAgentAdapter, CodexAdapter, ProviderCapabilities
from .dispatcher import Dispatcher
from .gating import MergeGate
from .runner import IsolatedTestRunner
from .service import ExecutionService
from .transport import (
    CancellationToken,
    ExecutionDenied,
    LocalWorkerTransport,
    safe_environment,
)
from .wiring import build_execution_service

__all__ = [
    "AsyncAgentAdapter",
    "build_execution_service",
    "CancellationToken",
    "CodexAdapter",
    "Dispatcher",
    "ExecutionDenied",
    "ExecutionService",
    "IsolatedTestRunner",
    "LocalWorkerTransport",
    "MergeGate",
    "ProviderCapabilities",
    "safe_environment",
]
