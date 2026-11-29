"""Validate persisted operator policy and intersect it with task scope."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field

from app.contracts.domain import BranchRef, Contract, RepoPath
from app.contracts.ports import CapabilityId
from app.db import Policy

_PROTECTED_NAMES = {".git", ".ssh", ".aws", ".gnupg", "credentials", "secrets"}
_KEY_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_SSH_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "ssh_host_")


def _protected_part(part: str) -> bool:
    lower = part.casefold()
    return (
        part.rstrip(" .") != part or lower in _PROTECTED_NAMES or lower.endswith(_KEY_SUFFIXES)
        or lower.startswith((".env", "credentials.", "secrets.", *_SSH_PREFIXES))
    )


def protect_path(path: str) -> str:
    path.encode("utf-8")
    if any(ord(char) < 32 or ord(char) == 127 for char in path) or any(map(_protected_part, path.split("/"))):
        raise ValueError("Protected or noncanonical repository path")
    return path


ScopedPath = Annotated[RepoPath, AfterValidator(protect_path)]
Selector = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")]


class PolicyRule(Contract):
    effect: Literal["allow", "deny"]
    capability_id: CapabilityId
    roles: tuple[Selector, ...] = ()
    providers: tuple[Selector, ...] = ()
    refs: tuple[BranchRef, ...] = ()
    tasks: tuple[UUID, ...] = ()
    paths: tuple[ScopedPath, ...] = ()

    def matches(self, capability_id: str, *, role: str, provider: str, ref: str, task_id: UUID) -> bool:
        return (
            self.capability_id == capability_id and (not self.roles or role in self.roles)
            and (not self.providers or provider in self.providers) and (not self.refs or ref in self.refs)
            and (not self.tasks or task_id in self.tasks)
        )


class Limits(Contract):
    max_grant_seconds: Annotated[int, Field(strict=True, ge=1, le=900)] = 300
    max_calls: Annotated[int, Field(strict=True, ge=1, le=100)] = 20
    max_read_bytes: Annotated[int, Field(strict=True, ge=1, le=65_536)] = 16_384


def within(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def intersect(left: tuple[str, ...], right: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({
        narrow for a in left for b in right
        if (narrow := a if within(a, b) else b if within(b, a) else None) is not None
    }))


class PathScope(Contract):
    allowed: tuple[ScopedPath, ...]
    denied: tuple[ScopedPath, ...]

    def allows(self, path: str) -> bool:
        return any(within(path, prefix) for prefix in self.allowed) and not any(
            within(path, prefix) for prefix in self.denied
        )


class CompiledPolicy(Contract):
    rules: tuple[PolicyRule, ...]
    limits: Limits

    def paths(self, capability_id: str, *, role: str, provider: str, ref: str, task_id: UUID,
              task_paths: tuple[str, ...]) -> PathScope:
        rules = [
            rule for rule in self.rules
            if rule.matches(capability_id, role=role, provider=provider, ref=ref, task_id=task_id)
        ]
        if any(rule.effect == "deny" and not rule.paths for rule in rules):
            return PathScope(allowed=(), denied=())
        allowed = tuple(path for rule in rules if rule.effect == "allow" for path in (rule.paths or task_paths))
        denied = tuple(sorted({path for rule in rules if rule.effect == "deny" for path in rule.paths}))
        allowed = intersect(task_paths, allowed)
        return PathScope(allowed=tuple(path for path in allowed if not any(within(path, d) for d in denied)), denied=denied)


def compile_policy(policy: Policy) -> CompiledPolicy:
    return CompiledPolicy.model_validate({"rules": policy.rules, "limits": policy.limits})
