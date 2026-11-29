import unittest
from uuid import uuid4

from pydantic import ValidationError

from app.contracts.domain import Event, GraphRecord, Snapshot, SourceSpan, Usage
from app.main import contract_openapi, health


class ContractTest(unittest.TestCase):
    def test_snapshot_requires_complete_overlay_identity(self):
        fields = dict(id=uuid4(), project_id=uuid4(), ref="refs/heads/main", commit_sha="a" * 40)
        with self.assertRaises(ValidationError):
            Snapshot(**fields, overlay_hash="b" * 64)
        with self.assertRaises(ValidationError):
            Snapshot(**fields, overlay_hash="b" * 64, overlay_generation=1)
        overlay = Snapshot(**fields, worktree_id=uuid4(), overlay_hash="b" * 64, overlay_generation=1)
        self.assertEqual(Snapshot.model_validate_json(overlay.model_dump_json()), overlay)

    def test_evidence_scope_and_source_span(self):
        with self.assertRaises(ValidationError):
            SourceSpan(path="app/main.py", start_line=2, end_line=1)
        with self.assertRaises(ValidationError):
            SourceSpan(path="app/../main.py", start_line=1, end_line=2)
        fields = dict(id=uuid4(), project_id=uuid4(), subject_id=uuid4(), predicate="handles",
                      value="health", evidence_ids=(uuid4(),), status="observed", revision=1)
        with self.assertRaises(ValidationError):
            GraphRecord(**fields, layer="structural", approved_decision_id=uuid4())
        with self.assertRaises(ValidationError):
            GraphRecord(**fields, layer="intentional")
        self.assertIsNotNone(GraphRecord(**fields, layer="intentional", approved_decision_id=uuid4()))

    def test_usage_and_event_roundtrip(self):
        fields = dict(call_id=uuid4(), provider="test", model="test", category="routing", duration_ms=1)
        self.assertIsNone(Usage(**fields, count_source="unknown").input_tokens)
        with self.assertRaises(ValidationError):
            Usage(**fields, count_source="provider", input_tokens=2, cached_input_tokens=3)
        event = Event(seq=1, project_id=uuid4(), kind="task.changed", payload={"version": 2},
                      timestamp="2026-11-29T05:30:00+05:30")
        self.assertEqual(event.model_dump(mode="json")["timestamp"], "2026-11-29T00:00:00Z")
        self.assertEqual(Event.model_validate_json(event.model_dump_json()), event)

    def test_openapi_publishes_health_and_shared_types(self):
        schema = contract_openapi()
        self.assertEqual(health().status, "ok")
        self.assertTrue({
            "/api/v1/health", "/api/v1/projects", "/api/v1/projects/{project_id}/tasks",
        }.issubset(schema["paths"]))
        models = schema["components"]["schemas"]
        self.assertIn("Snapshot", models)
        self.assertIn("Event", models)
        self.assertEqual(models["Evidence"]["properties"]["span"]["anyOf"][0]["$ref"],
                         "#/components/schemas/SourceSpan")
