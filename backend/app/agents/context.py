"""Pinned, opt-in instructions shared between board chat and repository work."""

from app.capabilities.skills import SkillScopeRequest, SkillService
from app.cognition.redaction import redact_excerpt
from app.projects.service import ProjectService

from .local import Blocked


def safe_text(text: str) -> bool:
    return not ("\0" in text or redact_excerpt(text)[1]
                or any(0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in text))


def instructions(db, project, scope):
    service = SkillService(db, ProjectService(db))
    request = SkillScopeRequest(snapshot_id=scope.snapshot_id, ref=scope.ref, commit_sha=scope.commit_sha)
    skills = {}
    for entry in service.list(project, request).entries:
        if not entry.enabled or entry.review_required:
            continue
        detail = service.detail(project, request, entry.path)
        if not detail.entry.enabled or detail.entry.content_hash != entry.content_hash:
            raise Blocked("Project skills changed. Refresh and try again.")
        if detail.redacted or detail.truncated or not safe_text(detail.excerpt):
            continue
        if len(skills) >= 6 or sum(len(s["text"].encode()) for s in skills.values()) + len(detail.excerpt.encode()) > 16384:
            break
        skills[entry.path] = {"hash": entry.content_hash, "text": detail.excerpt}
    return skills
