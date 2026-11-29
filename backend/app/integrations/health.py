"""Results of explicit dependency probes."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Probe:
    dependency: str
    state: Literal["available", "unavailable", "configured"]
    detail: str
    version: str | None = None
