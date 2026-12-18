"""Offline checks for exact evidence, redaction, and durable extraction."""

from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from app.cognition.extraction import EvidenceExtractor, MAX_CANDIDATES
from app.cognition.redaction import redact_excerpt
from app.contracts.domain import Evidence, Project, Snapshot
from app.contracts.ports import ExtractionModel, ExtractionRequest, FactCandidate, ModelLimits
from app.db import Database
from app.knowledge.extraction import ExtractionWorker
from app.knowledge.intake import KnowledgeIntake
from app.knowledge.types import KnowledgeSubmission

MAIN = "refs/heads/main"
FEATURE = "refs/heads/feature"
MODEL_LIMITS = ModelLimits(max_input_bytes=4096, max_output_tokens=128, max_requests=1)


def request(text: str, *, allowed=("owner",), limits=MODEL_LIMITS) -> ExtractionRequest:
    snapshot = Snapshot(id=uuid4(), project_id=uuid4(), ref=MAIN, commit_sha="a" * 40, state="ready")
    evidence = Evidence(
        id=uuid4(), project_id=snapshot.project_id, snapshot_id=snapshot.id, kind="note",
        content_hash=sha256(text.encode("utf-8")).hexdigest(), source_id=uuid4(),
    )
    return ExtractionRequest(snapshot=snapshot, evidence=evidence, excerpt=text,
                             allowed_predicates=allowed, limits=limits)


def candidate(req: ExtractionRequest, text: str, *, predicate="owner", **changes):
    start = req.excerpt.index(text)
    return FactCandidate(
        evidence_id=req.evidence.id, predicate=predicate, value=text, excerpt_start=start, excerpt_end=start + len(text),
    ).model_copy(update=changes)


class ExtractorTests(TestCase):
    def test_deterministic_json_and_key_values_preserve_scalar_values_and_exact_offsets(self):
        text = '{"status":"failed","count":3,"healthy":false,"message":"café","empty":null}\r\nstatus=retry'
        req = request(text, allowed=("status", "count", "healthy", "message", "empty"))
        provider = Mock(spec=ExtractionModel)
        result = EvidenceExtractor(provider, provider_version="stub-1").review(req)
        self.assertEqual(result.mode, "fallback")
        self.assertEqual(result.reason_code, "structured_fields")
        self.assertEqual([(item.predicate, item.value) for item in result.candidates], [
            ("status", "failed"), ("count", 3), ("healthy", False), ("message", "café"), ("empty", None),
            ("status", "retry"),
        ])
        self.assertEqual([text[item.excerpt_start:item.excerpt_end] for item in result.candidates],
                         ['"failed"', "3", "false", '"café"', "null", "retry"])
        self.assertTrue(all(item.evidence_id == req.evidence.id for item in result.candidates))
        provider.extract.assert_not_called()

    def test_provider_only_sees_redacted_same_length_excerpt_and_one_call_budget(self):
        secrets = (
            "fixture-password", "fixture-second-secret", "fixture-bearer-value",
            "ghp_abcdefghij123456789012345678901", "username:fixture-connection-pass", "fixture-private-key",
        )
        text = (
            f'The owner is Zoë.\r\nPASSWORD={secrets[0]}\r\n'
            f'{{"api_key":\r\n "{secrets[1]}"}}\r\n'
            f'Use Bearer {secrets[2]} and token {secrets[3]}.\r\n'
            f'Use postgres://{secrets[4]}@localhost/example.\r\n'
            f'-----BEGIN PRIVATE KEY-----\n{secrets[5]}\n-----END PRIVATE KEY-----'
        )
        req = request(text, allowed=("owner", "api_key"), limits=MODEL_LIMITS.model_copy(update={"max_requests": 7}))
        provider = Mock(spec=ExtractionModel)
        provider.extract.return_value = (candidate(req, "Zoë"),)
        extractor = EvidenceExtractor(provider, provider_version="stub-2")
        reviewed = extractor.review(req)
        sent = provider.extract.call_args.args[0]
        self.assertEqual(len(sent.excerpt), len(text))
        self.assertEqual(sent.allowed_predicates, ("owner",))
        self.assertEqual((sent.limits.max_requests, sent.limits.max_output_tokens), (1, 128))
        self.assertTrue(all(secret not in sent.excerpt for secret in secrets))
        self.assertEqual(reviewed.mode, "model")
        self.assertEqual(reviewed.extractor_version, "stub-2")
        self.assertEqual(reviewed.candidates[0].value, "Zoë")
        provider.extract.assert_called_once()
        self.assertEqual(req.excerpt, text)

    def test_invalid_provider_batch_is_discarded_as_a_whole(self):
        req = request("The owner is Zoë.\npassword=fixture-mask")
        valid = candidate(req, "Zoë")
        invalid = [
            candidate(req, "Zoë", value="Different"),
            candidate(req, "Zoë", predicate="approved"),
            candidate(req, "Zoë", evidence_id=uuid4()),
            candidate(req, "Zoë", excerpt_end=len(req.excerpt) + 1),
            candidate(req, "fixture-mask"),
            FactCandidate.model_construct(),
        ]
        for bad in invalid:
            with self.subTest(bad=repr(bad)):
                provider = Mock(spec=ExtractionModel)
                provider.extract.return_value = (valid, bad)
                outcome = EvidenceExtractor(provider, provider_version="stub").review(req)
                self.assertEqual((outcome.mode, outcome.reason_code, outcome.candidates),
                                 ("abstained", "provider_invalid", ()))
        provider = Mock(spec=ExtractionModel)
        provider.extract.return_value = (valid,) * (MAX_CANDIDATES + 1)
        self.assertEqual(EvidenceExtractor(provider, provider_version="stub").review(req).reason_code, "provider_invalid")

    def test_scope_hash_and_budgets_are_checked_before_dispatch(self):
        provider = Mock(spec=ExtractionModel)
        extractor = EvidenceExtractor(provider, provider_version="stub")
        req = request("The owner is Zoë.")
        with self.assertRaisesRegex(ValueError, "evidence hash"):
            extractor.review(req.model_copy(update={"excerpt": "The owner is Mara."}))
        with self.assertRaisesRegex(ValueError, "available snapshot"):
            extractor.review(req.model_copy(update={"snapshot": req.snapshot.model_copy(update={"id": uuid4()})}))
        with self.assertRaisesRegex(ValueError, "predicate allowlist"):
            extractor.review(req.model_copy(update={"allowed_predicates": ("some sentence",)}))
        for limits, reason in (
            (MODEL_LIMITS.model_copy(update={"max_requests": 0}), "provider_budget_exhausted"),
            (MODEL_LIMITS.model_copy(update={"max_input_bytes": 8}), "input_limit"),
            (MODEL_LIMITS.model_copy(update={"max_input_bytes": 64}), "provider_input_limit"),
        ):
            self.assertEqual(extractor.review(req.model_copy(update={"limits": limits})).reason_code, reason)
        self.assertEqual(EvidenceExtractor().review(req).reason_code, "provider_unconfigured")
        provider.extract.assert_not_called()

    def test_predicate_compares_a_symbol_without_exposing_literals(self):
        source = "assert [v for token, v in result if token == Kind.Name] == []"
        self.assertEqual(redact_excerpt(source), (source, ()))
        for line in ("token = Kind.Name", "token==abc", "token = = Kind.Name", "if token == 'secret':",
                     "if token == Kind.Name-suffix:", "password=abc", "if token == Kind.Name: password='secret'",
                     "if token == Kind.ghp_abcdefghij123456789012345678901:"):
            self.assertTrue(redact_excerpt(line)[1], line)

    def test_redacted_values_never_enter_local_candidate_output(self):
        text = '{"password":"mask this","status":"failed"}\nowner=ghp_abcdefghij123456789012345678901'
        req = request(text, allowed=("password", "status", "owner"))
        review = EvidenceExtractor().review(req)
        self.assertEqual([(item.predicate, item.value) for item in review.candidates], [("status", "failed")])
        visible, ranges = redact_excerpt(text)
        self.assertGreaterEqual(len(ranges), 2)
        self.assertEqual(visible.index("failed"), text.index("failed"))

    def test_malformed_unicode_escape_remains_valid_source_text(self):
        req = request(r'status="\ud800"', allowed=("status",))
        review = EvidenceExtractor().review(req)
        self.assertEqual(review.candidates[0].value, r'"\ud800"')
        self.assertIn(r"\\ud800", review.model_dump_json())


class ExtractionWorkerTests(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "factory.sqlite3"
        self.db = Database(self.path, busy_timeout_ms=200)
        self.db.migrate()
        self.project = Project(id=uuid4(), repo_root=str(directory / "repo"),
                               integration_ref=MAIN, goal="Extract fixtures", policy_version=1)
        self.main = Snapshot(id=uuid4(), project_id=self.project.id, ref=MAIN, commit_sha="a" * 40, state="ready")
        self.feature = self.main.model_copy(update={"id": uuid4(), "ref": FEATURE, "commit_sha": "b" * 40})
        with self.db.transaction(self.project.id) as repos:
            repos.projects.add(self.project)
            repos.snapshots.add(self.main)
            repos.snapshots.add(self.feature)
        self.intake = KnowledgeIntake(self.db, self.project.id)

    def submit(self, content: str | bytes, *, kind="log"):
        return self.intake.ingest(KnowledgeSubmission(
            snapshot_id=self.main.id, ref=MAIN, kind=kind, content=content,
        ))

    def test_queue_completion_is_persistent_scoped_and_does_not_publish_facts(self):
        submission = self.submit("status=failed\r\n")
        worker = ExtractionWorker(self.db, self.project.id)
        self.assertIsNone(worker.run_next(self.feature.id, allowed_predicates=("status",)))
        run = worker.run_next(self.main.id, allowed_predicates=("status",))
        self.assertEqual(run.job.state, "completed")
        self.assertEqual(run.result.outcome.candidates[0].value, "failed")
        self.assertEqual(run.result.content_hash, submission.original.content_hash)
        self.assertIsNone(worker.run_next(self.main.id, allowed_predicates=("status",)))
        with Database(self.path).read(self.project.id) as repos:
            self.assertEqual(repos.extractions.get(self.main.id, run.job.id), run.result)
            self.assertIsNone(repos.extractions.get(self.feature.id, run.job.id))
            self.assertEqual(repos.extractions.for_snapshot(self.main.id), (run.result,))
            self.assertEqual(repos.notes.get(self.main.id, submission.original.id).content, b"status=failed\r\n")
            self.assertEqual(repos.graph.list(), [])

    def test_provider_runs_outside_database_transaction_and_binary_abstains(self):
        submission = self.submit("The owner is Zoë.", kind="note")
        provider = Mock(spec=ExtractionModel)

        def complete(req):
            with self.db.transaction(self.project.id) as repos:
                self.assertEqual(repos.notes.for_original(self.main.id, submission.original.id).state, "running")
            return (candidate(req, "Zoë"),)

        provider.extract.side_effect = complete
        worker = ExtractionWorker(self.db, self.project.id, EvidenceExtractor(provider, provider_version="stub"))
        result = worker.run_next(self.main.id, allowed_predicates=("owner",), limits=MODEL_LIMITS)
        self.assertEqual(result.result.outcome.mode, "model")
        binary = self.submit(b"\xff\xfe")
        result = worker.run_next(self.main.id, allowed_predicates=("owner",), limits=MODEL_LIMITS)
        self.assertEqual((result.job.state, result.result.outcome.reason_code), ("completed", "binary_original"))
        self.assertEqual(result.result.note_id, binary.original.id)
        provider.extract.assert_called_once()

    def test_recovery_never_reuses_a_consumed_provider_budget(self):
        submission = self.submit("The owner is Zoë.", kind="note")
        with self.db.transaction(self.project.id) as repos:
            repos.notes.claim(self.main.id, now=submission.original.created_at - timedelta(seconds=2), lease_seconds=1)
        provider = Mock(spec=ExtractionModel)
        worker = ExtractionWorker(self.db, self.project.id, EvidenceExtractor(provider, provider_version="stub"))
        result = worker.run_next(self.main.id, allowed_predicates=("owner",), limits=MODEL_LIMITS)
        self.assertEqual(result.job.attempts, 2)
        self.assertEqual(result.result.outcome.reason_code, "provider_budget_exhausted")
        provider.extract.assert_not_called()

    def test_invalid_stored_evidence_records_failure_without_candidate_result(self):
        submission = self.submit("status=failed")
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute(
                "UPDATE evidence SET content_hash = ? WHERE project_id = ? AND id = ?",
                ("0" * 64, str(self.project.id), str(submission.evidence.id)),
            )
        outcome = ExtractionWorker(self.db, self.project.id).run_next(self.main.id, allowed_predicates=("status",))
        self.assertIsNone(outcome.result)
        self.assertEqual(outcome.job.state, "failed")
        with self.db.read(self.project.id) as repos:
            self.assertEqual(repos.extractions.for_snapshot(self.main.id), ())
            event = repos.events.after()[-1]
            self.assertEqual(event.kind, "knowledge.extraction.failed")
            self.assertEqual(event.payload["reason"], "invalid_evidence")
            self.assertNotIn("status=failed", repr(event.payload))

    def test_result_write_failure_rolls_back_job_completion(self):
        submission = self.submit("status=failed")
        with patch("app.db.extraction_results.ExtractionResults.add", side_effect=RuntimeError("write failed")):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                ExtractionWorker(self.db, self.project.id).run_next(self.main.id, allowed_predicates=("status",))
        with self.db.read(self.project.id) as repos:
            self.assertEqual(repos.notes.for_original(self.main.id, submission.original.id).state, "running")
            self.assertEqual(repos.extractions.for_snapshot(self.main.id), ())
