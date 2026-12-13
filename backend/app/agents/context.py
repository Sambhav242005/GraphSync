"""Pinned, opt-in instructions shared between board chat and repository work."""

from app.capabilities.skills import SkillScopeRequest, SkillService
from app.cognition.redaction import redact_excerpt
from app.projects.service import ProjectService

from .local import Blocked


def safe_text(text: str) -> bool:
    return not ("\0" in text or redact_excerpt(text)[1]
                or any(0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in text))


def skill_catalog(db, project, scope):
    service = SkillService(db, ProjectService(db))
    request = SkillScopeRequest(snapshot_id=scope.snapshot_id, ref=scope.ref, commit_sha=scope.commit_sha)
    return {e.path: e for e in service.list(project, request).entries
            if e.enabled and not e.review_required and safe_text(e.name) and safe_text(e.purpose)}


def instructions(db, project, scope, pins=None):
    service = SkillService(db, ProjectService(db))
    request = SkillScopeRequest(snapshot_id=scope.snapshot_id, ref=scope.ref, commit_sha=scope.commit_sha)
    if pins is None:
        pins = {p: entry.content_hash for p, entry in skill_catalog(db, project, scope).items()}
    skills = {}
    for path, expected in pins.items():
        detail = service.detail(project, request, path)
        if not detail.entry.enabled or detail.entry.review_required or detail.entry.content_hash != expected:
            raise Blocked("Project skills changed. Refresh and try again.")
        if detail.redacted or detail.truncated or not safe_text(detail.excerpt):
            continue
        if len(skills) >= 6 or sum(len(s["text"].encode()) for s in skills.values()) + len(detail.excerpt.encode()) > 16384:
            break
        skills[path] = {"hash": expected, "text": detail.excerpt}
    return skills
