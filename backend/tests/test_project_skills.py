"""Offline tests for project skill discovery, selection and Cloudflare advisory routing."""

import asyncio
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.capabilities.skills import SkillRankRequest, SkillSelectionRequest, SkillService
from app.db import Database, WriteConflict
from app.integrations.cloudflare import CloudflareDecisionModel
from app.main import app, contract_openapi
from app.projects.models import ProjectRegistration
from app.projects.service import ProjectError, ProjectService

TOKEN = "skills-test-token"
MAIN = "refs/heads/main"
ACCOUNT = "a" * 32
SECRET = "ghp_" + "s" * 30
ALPHA = """---
name: alpha skill
description: Inspect alpha with password=secret
version: 1.2
---
# Alpha
Use API token {secret} for demonstration.
""".format(secret=SECRET)
BETA = """---
name: beta skill
description: Inspect beta
version: 2.0
---
Beta body is never sent to a model.
"""


class SkillIntegrationTest(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, GRAPHSYNC_SYSTEM1="local"))
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.repo = folder / "repo"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        for name, body in (("alpha", ALPHA), ("beta", BETA), ("Private", BETA)):
            target = self.repo / ".claude" / "skills" / name / "SKILL.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body, encoding="utf-8")
        target = self.repo / ".opencode" / "skills" / "gamma" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(BETA.replace("beta", "gamma").replace("Beta", "Gamma"), encoding="utf-8")
        (self.repo / ".env").write_text(f"API_TOKEN={SECRET}\n", encoding="utf-8")
        self.git("add", "--all")
        self.git("commit", "-m", "Add project skills")
        database = Database(folder / "state.sqlite3")
        database.migrate()
        self.database = database
        self.projects = ProjectService(database)
        self.project = self.projects.register(ProjectRegistration(
            repo_root=str(self.repo), integration_ref=MAIN, goal="Review project skills.",
        )).project
        self.snapshot = self.projects.branches(self.project.id).snapshots[0]
        self.service = SkillService(database, self.projects)

    def git(self, *args, input_text=None):
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        result = run(
            ["git", "-c", "user.name=GraphSync Test", "-c", "user.email=tests@example.invalid",
             "-C", str(self.repo), *args], text=True, env=env, capture_output=True,
            input=input_text, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, message):
        self.git("add", "--all")
        self.git("commit", "-m", message)

    def scope(self, snapshot=None):
        snapshot = snapshot or self.snapshot
        return snapshot.id, snapshot.ref, snapshot.commit_sha

    def listing(self, service=None, snapshot=None):
        snapshot_id, ref, commit = self.scope(snapshot)
        from app.capabilities.skills import SkillScopeRequest
        return (service or self.service).list(self.project.id, SkillScopeRequest(
            snapshot_id=snapshot_id, ref=ref, commit_sha=commit,
        ))

    def enable(self, entry, *, expected_version=0, content_hash=None, enabled=True, service=None):
        snapshot_id, ref, commit = self.scope()
        return (service or self.service).select(self.project.id, SkillSelectionRequest(
            snapshot_id=snapshot_id, ref=ref, commit_sha=commit, path=entry.path,
            expected_version=expected_version, expected_content_hash=content_hash or entry.content_hash,
            enabled=enabled,
        ))

    def test_account_instructions_require_current_safe_enabled_content(self):
        from app.agents.context import instructions
        from app.capabilities.skills import SkillScopeRequest

        def loaded():
            scope = SkillScopeRequest(snapshot_id=self.snapshot.id, ref=MAIN, commit_sha=self.snapshot.commit_sha)
            return instructions(self.database, self.project.id, scope)

        self.assertEqual(loaded(), {})
        alpha, beta, _ = self.listing().entries
        self.enable(alpha)
        self.enable(beta)
        current = loaded()
        self.assertEqual(list(current), [beta.path])
        self.assertEqual(current[beta.path]["hash"], beta.content_hash)
        self.assertEqual(current[beta.path]["text"].splitlines(), BETA.splitlines())
        from app.agents.chat import Conversation, Reply, chat
        request = Conversation(snapshot_id=self.snapshot.id, ref=MAIN, commit_sha=self.snapshot.commit_sha,
                               messages=({"role": "user", "text": "What skills are enabled?"},))
        reply = Reply(message="Beta", action="none", task_id="", title="", acceptance=[])
        with patch("app.agents.chat.codex_json", return_value=reply) as client:
            result = chat(self.database, self.project.id, request)
            self.assertEqual(result.skills, (beta.path,))
            self.assertEqual(client.call_args.args[2]["skills"], current)
        (self.repo / beta.path).write_text(BETA + "Changed instructions", encoding="utf8")
        self.commit("Update skill")
        self.snapshot = self.projects.branches(self.project.id).snapshots[0]
        self.assertEqual(loaded(), {})

    def test_discovery_is_bounded_and_detail_redacts_lazily(self):
        view = self.listing()
        paths = [entry.path for entry in view.entries]
        self.assertEqual(paths, [
            ".claude/skills/alpha/SKILL.md", ".claude/skills/beta/SKILL.md",
            ".opencode/skills/gamma/SKILL.md",
        ])
        self.assertFalse(view.truncated)
        alpha = view.entries[0]
        self.assertNotIn(SECRET, repr(view))
        self.assertNotIn("Alpha body", repr(view))
        self.assertEqual(alpha.version, "1.2")
        self.assertEqual(len(alpha.content_hash), 64)
        self.assertFalse(alpha.enabled)
        from app.capabilities.skills import SkillScopeRequest
        detail = self.service.detail(self.project.id, SkillScopeRequest(
            snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
        ), alpha.path)
        self.assertTrue(detail.redacted)
        self.assertNotIn(SECRET, detail.excerpt)
        self.assertIn("Alpha", detail.excerpt)
        with self.assertRaises(ProjectError):
            self.service.detail(self.project.id, SkillScopeRequest(
                snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
            ), ".claude/skills/link/SKILL.md")

    def test_selection_conflicts_have_no_side_effects_and_prior_pins_need_rereview(self):
        alpha = self.listing().entries[0]
        saved = self.enable(alpha)
        self.assertTrue(saved.eligible)
        self.assertEqual(saved.version, 1)
        with self.assertRaises(WriteConflict):
            self.enable(alpha)  # stale expected version
        with self.assertRaises(WriteConflict):
            self.enable(alpha, content_hash="0" * 64)  # stale expected source hash
        with self.database.read(self.project.id) as repos:
            self.assertEqual(len([event for event in repos.events.after(0)
                                  if event.kind == "capability.selected"]), 1)
            self.assertEqual(repos.skill_selections.get(self.snapshot.ref, alpha.path).version, 1)
            self.assertEqual(repos.skill_selections.get(self.snapshot.ref, alpha.path).content_hash, alpha.content_hash)

        body = self.repo / ".claude" / "skills" / "alpha" / "SKILL.md"
        body.write_text(ALPHA + "\nRevised instructions.\n", encoding="utf-8")
        self.commit("Revise alpha")
        from app.capabilities.skills import SkillScopeRequest
        current = self.projects.branches(self.project.id).snapshots[0]
        updated = self.service.list(self.project.id, SkillScopeRequest(
            snapshot_id=current.id, ref=current.ref, commit_sha=current.commit_sha,
        )).entries[0]
        self.assertNotEqual(updated.content_hash, alpha.content_hash)
        self.assertTrue(updated.review_required)
        self.assertFalse(updated.enabled)
        self.assertEqual(updated.selection_version, 1)
        with self.assertRaises(WriteConflict):
            self.service.select(self.project.id, SkillSelectionRequest(
                snapshot_id=current.id, ref=current.ref, commit_sha=current.commit_sha, path=updated.path,
                expected_version=1, expected_content_hash=alpha.content_hash, enabled=True,
            ))
        with self.database.read(self.project.id) as repos:
            self.assertEqual(len(repos.events.after(0)), 1)
            self.assertEqual(repos.skill_selections.get(current.ref, updated.path).version, 1)
        reviewed = self.service.select(self.project.id, SkillSelectionRequest(
            snapshot_id=current.id, ref=current.ref, commit_sha=current.commit_sha, path=updated.path,
            expected_version=1, expected_content_hash=updated.content_hash, enabled=True,
        ))
        self.assertTrue(reviewed.eligible)
        self.assertEqual(reviewed.version, 2)

    def test_cloudflare_ranking_uses_documented_envelope_and_opaque_ids(self):
        entries = self.listing().entries
        for entry in entries:
            self.enable(entry)
        captured = []

        def envelope(choice, probabilities):
            return {"success": True, "result": {"model": "clef-flash", "answers": {
                "select_skill": {"type": "choice", "choice": choice,
                                 "confidence": 0.91, "probabilities": probabilities},
            }, "usage": {"input_tokens": 120, "output_tokens": 3}}}

        def transport(url, payload, headers, timeout):
            captured.append((url, payload, headers, timeout))
            criteria = payload["questions"]["select_skill"]["criteria"]
            chosen = next(identifier for identifier, label in criteria.items() if label == "alpha skill")
            return envelope(chosen, {chosen: 0.91, "no_match": 0.09})

        service = SkillService(self.database, self.projects, decision_factory=lambda limits: (
            CloudflareDecisionModel(ACCOUNT, "cf-secret", limits, transport=transport)
        ))
        view = service.rank(self.project.id, SkillRankRequest(
            snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
            purpose="Review alpha with password=" + SECRET, hosted=True,
        ))
        self.assertEqual(view.selected_paths, (".claude/skills/alpha/SKILL.md",))
        self.assertEqual((view.provider.source, view.provider.state, view.provider.model), (
            "cloudflare", "used", "clef-flash",
        ))
        self.assertEqual((view.provider.request_count, view.usage["input_tokens"]), (1, 120))
        self.assertEqual(len(captured), 1)
        url, payload, headers, timeout = captured[0]
        self.assertTrue(url.endswith(f"/{ACCOUNT}/ai/run/@cf/cloudflare/clef-flash"))
        self.assertEqual(payload["model"], "clef-flash")
        self.assertIsInstance(payload["state"], str)
        self.assertEqual(set(payload["questions"]), {"select_skill"})
        question = payload["questions"]["select_skill"]
        self.assertEqual(question["type"], "choice")
        self.assertIn("no-match sentinel", question["instructions"])
        criteria = question["criteria"]
        self.assertIn("no_match", criteria)
        self.assertEqual(criteria["no_match"], "No matching skill")
        self.assertEqual(len(criteria), len(entries) + 1)
        self.assertTrue(set(criteria).issubset({entry.id for entry in entries} | {"no_match"}))
        self.assertLessEqual(timeout, 5)
        self.assertEqual(headers["Authorization"], "Bearer cf-secret")
        sent = repr(payload)
        for leak in (SECRET, "Alpha body", "SKILL.md", str(self.repo)):
            self.assertNotIn(leak, sent)

    def test_single_skill_has_sentinel_and_abstention_is_honored(self):
        self.enable(self.listing().entries[0])
        seen = []

        def transport(url, payload, headers, timeout):
            seen.append(payload)
            return {"success": True, "result": {"model": "clef-flash", "answers": {
                "select_skill": {"type": "choice", "choice": "no_match",
                                 "confidence": 0.87, "probabilities": {"no_match": 0.87}},
            }, "usage": {"input_tokens": 50}}}

        service = SkillService(self.database, self.projects, decision_factory=lambda limits: (
            CloudflareDecisionModel(ACCOUNT, "cf-secret", limits, transport=transport)
        ))
        view = service.rank(self.project.id, SkillRankRequest(
            snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
            purpose="unrelated topic", hosted=True,
        ))
        self.assertEqual(view.mode, "abstained")
        self.assertEqual(view.selected_paths, ())
        self.assertEqual(view.provider.state, "abstained")
        self.assertEqual(len(seen[0]["questions"]["select_skill"]["criteria"]), 2)

    def test_unknown_or_malformed_hosted_answers_fall_back_and_jev_uses_unified_endpoint(self):
        entries = self.listing().entries
        for entry in entries:
            self.enable(entry)
        bad_envelopes = [
            {"success": True, "result": {"answers": {"select_skill": {
                "type": "choice", "choice": "outside", "confidence": 0.9}}}},
            {"success": True, "result": {"answers": {"select_skill": {
                "type": "ranked", "choice": entries[0].id}}}},
            {"success": True, "result": {"answer": entries[0].id}},
            {"success": True, "result": {"answers": {"other_question": {
                "type": "choice", "choice": entries[0].id}}}},
        ]
        for envelope in bad_envelopes:
            with self.subTest(envelope=envelope):
                invalid = SkillService(self.database, self.projects, decision_factory=lambda limits: (
                    CloudflareDecisionModel(ACCOUNT, "cf-secret", limits, transport=lambda *args: envelope)
                ))
                fallback = invalid.rank(self.project.id, SkillRankRequest(
                    snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
                    purpose="review alpha", hosted=True,
                ))
                self.assertEqual((fallback.mode, fallback.provider.state), ("fallback", "fallback"))
                self.assertEqual(fallback.selected_paths, (".claude/skills/alpha/SKILL.md",))

        seen = []

        def jev(url, payload, headers, timeout):
            seen.append((url, payload))
            criteria = payload["input"]["questions"]["select_skill"]["criteria"]
            choice = next(key for key, label in criteria.items() if label == "beta skill")
            return {"success": True, "result": {"model": "typesafe/jev-1.14.0", "answers": {
                "select_skill": {"type": "choice", "choice": choice, "probabilities": {choice: 0.7}},
            }, "usage": {"total_tokens": 40}}}

        jev_service = SkillService(self.database, self.projects, decision_factory=lambda limits: (
            CloudflareDecisionModel(ACCOUNT, "cf-secret", limits, model="typesafe/jev-1.14.0", transport=jev)
        ))
        view = jev_service.rank(self.project.id, SkillRankRequest(
            snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
            purpose="review beta", hosted=True,
        ))
        self.assertEqual(view.provider.model, "typesafe/jev-1.14.0")
        self.assertEqual(view.selected_paths, (".claude/skills/beta/SKILL.md",))
        self.assertTrue(seen[0][0].endswith(f"/{ACCOUNT}/ai/run"))
        self.assertNotIn("@cf", seen[0][0])
        self.assertIsInstance(seen[0][1]["input"]["questions"], dict)

    def test_unconfigured_routing_stays_local(self):
        entries = self.listing().entries
        self.enable(entries[0])
        with patch.dict(os.environ, {"GRAPHSYNC_ENABLE_CLOUDFLARE_DECISIONS": "0"}):
            view = self.service.rank(self.project.id, SkillRankRequest(
                snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
                purpose="review alpha", hosted=True,
            ))
        self.assertEqual((view.provider.source, view.provider.request_count), ("local-fallback", 0))

    def test_local_fallback_matches_purpose_words_and_abstains_on_unrelated_queries(self):
        for entry in self.listing().entries:
            self.enable(entry)
        request = lambda purpose: SkillRankRequest(  # noqa: E731
            snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
            purpose=purpose,
        )
        matched = self.service.rank(self.project.id, request("review alpha with beta"))
        unrelated = self.service.rank(self.project.id, request("unrelated purple warehouse"))
        self.assertEqual((matched.mode, matched.reason_code), ("fallback", "local_match"))
        self.assertEqual(matched.selected_paths, (
            ".claude/skills/alpha/SKILL.md", ".claude/skills/beta/SKILL.md",
        ))
        self.assertEqual((unrelated.mode, unrelated.reason_code), ("abstained", "no_local_match"))
        self.assertEqual(unrelated.selected_paths, ())

    def test_first_branch_decision_persists_exact_snapshot_before_outbox_event(self):
        self.git("switch", "-c", "feature/skills")
        target = self.repo / ".opencode" / "skills" / "delta" / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(BETA.replace("beta skill", "delta skill"), encoding="utf-8")
        self.commit("Add a branch-only skill")
        self.git("switch", "main")
        branches = self.projects.branches(self.project.id)
        feature = next(snapshot for snapshot in branches.snapshots if snapshot.ref == "refs/heads/feature/skills")
        with self.database.read(self.project.id) as repos:
            self.assertIsNone(repos.snapshots.get(feature.id))
        entry = self.listing(snapshot=feature).entries[0]
        saved = self.service.select(self.project.id, SkillSelectionRequest(
            snapshot_id=feature.id, ref=feature.ref, commit_sha=feature.commit_sha, path=entry.path,
            expected_version=0, expected_content_hash=entry.content_hash, enabled=True,
        ))
        self.assertTrue(saved.eligible)
        with self.database.read(self.project.id) as repos:
            persisted = repos.snapshots.get(feature.id)
            self.assertIsNotNone(persisted)
            self.assertEqual((persisted.ref, persisted.commit_sha), (feature.ref, feature.commit_sha))
            events = [event for event in repos.events.after(0) if event.kind == "capability.selected"]
            self.assertEqual(len(events), 1)
            self.assertEqual((events[0].snapshot_id, events[0].ref), (feature.id, feature.ref))
            self.assertEqual(repos.skill_selections.get(feature.ref, entry.path).actor, "operator")

    def test_caller_actor_is_rejected_and_invalid_encoding_is_omitted(self):
        entry = self.listing().entries[0]
        with self.assertRaises(ValueError):
            SkillSelectionRequest(
                snapshot_id=self.snapshot.id, ref=self.snapshot.ref, commit_sha=self.snapshot.commit_sha,
                path=entry.path, expected_version=0, expected_content_hash=entry.content_hash,
                enabled=True, actor="owner",
            )
        bad = self.repo / ".opencode" / "skills" / "binary" / "SKILL.md"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b"---\nname: invalid\n---\n\xff\xfe")
        self.commit("Add an invalid encoding skill")
        current = self.projects.branches(self.project.id).snapshots[0]
        view = self.listing(snapshot=current)
        self.assertTrue(view.truncated)
        self.assertNotIn(".opencode/skills/binary/SKILL.md", [entry.path for entry in view.entries])

    def test_authenticated_routes_publish_typed_contracts(self):
        schema = contract_openapi()
        for suffix in ("", "/detail", "/selection", "/rank"):
            self.assertIn(f"/api/v1/projects/{{project_id}}/skills{suffix}", schema["paths"])
        for name in ("SkillListView", "SkillDetailView", "SkillSelectionView", "SkillRankView"):
            self.assertIn(name, schema["components"]["schemas"])
        with patch.dict(os.environ, {"GRAPHSYNC_API_TOKEN": TOKEN}), patch.object(
            app.state, "skill_service", self.service, create=True,
        ):
            self.assertEqual(asyncio.run(self.fetch(None))[0], 401)
            status, body = asyncio.run(self.fetch(TOKEN))
        self.assertEqual(status, 200)
        self.assertEqual(body["scope"]["id"], str(self.snapshot.id))
        self.assertCountEqual([entry["path"] for entry in body["entries"]], [
            ".claude/skills/alpha/SKILL.md", ".claude/skills/beta/SKILL.md",
            ".opencode/skills/gamma/SKILL.md",
        ])

    async def fetch(self, token):
        headers = []
        if token:
            headers.append((b"authorization", f"Bearer {token}".encode()))
        sent = []

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            sent.append(message)

        scope_query = (
            f"snapshot={self.snapshot.id}&ref={self.snapshot.ref}&commit={self.snapshot.commit_sha}"
        ).encode()
        await app({
            "type": "http", "method": "GET",
            "path": f"/api/v1/projects/{self.project.id}/skills",
            "headers": headers, "query_string": scope_query, "scheme": "http", "http_version": "1.1",
            "client": ("127.0.0.1", 4567), "server": ("127.0.0.1", 8000),
        }, receive, send)
        return sent[0]["status"], json.loads(sent[1]["body"])
