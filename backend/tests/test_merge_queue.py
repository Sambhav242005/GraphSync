from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.contracts.domain import Project, Snapshot
from app.contracts.ports import CommandResult, VerificationResult
from app.db import Database
from app.workspace.git import GitError
from app.workspace.merge import MergeApproval, MergeQueue

from test_workspace import git


class MergeQueueTest(TestCase):
    target = "refs/heads/factory/integration/test-project"

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.managed = root / "managed"
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "GraphSync Test")
        git(self.repo, "config", "user.email", "graphsync@example.invalid")
        self.file = self.repo / "shared.py"
        self.base = self.commit("ORIGIN = 'base'\n", "Base")
        git(self.repo, "branch", self.target.removeprefix("refs/heads/"))
        git(self.repo, "switch", "-c", "feature")
        self.source = self.commit("ORIGIN = 'feature'\n", "Feature")
        git(self.repo, "switch", "main")
        self.db = Database(root / "graphsync.sqlite3")
        self.db.migrate()
        self.project, self.source_snapshot, self.queue = self.add_project(self.target)

    def add_project(self, ref):
        project = uuid4()
        source = Snapshot(id=uuid4(), project_id=project, ref="refs/heads/feature", commit_sha=self.source)
        with self.db.transaction(project) as repos:
            repos.projects.add(Project(id=project, repo_root=str(self.repo), integration_ref=ref,
                                       goal="Test merge candidates", policy_version=1))
            repos.snapshots.add(source)
        return project, source, MergeQueue(self.db, project, self.managed, owned_integration_ref=ref)

    def commit(self, content, message):
        self.file.write_text(content, encoding="utf-8", newline="\n")
        git(self.repo, "add", "shared.py")
        git(self.repo, "commit", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def verify(self, queue, candidate):
        git(self.repo, "diff", "--check", candidate.expected_target_sha, candidate.candidate_sha)
        report = VerificationResult(snapshot_id=candidate.candidate_snapshot_id,
                                    checks=(CommandResult(state="exited", exit_code=0),))
        return queue.record_checks(candidate.id, candidate.version, report)

    def approval(self, candidate):
        return MergeApproval(id=uuid4(), candidate_id=candidate.id, source_sha=candidate.source_sha,
                             expected_target_sha=candidate.expected_target_sha, candidate_sha=candidate.candidate_sha)

    def test_clean_candidate_publishes_only_after_checks_and_exact_approval(self):
        self.file.write_text("ORIGIN = 'dirty human data'\n", encoding="utf-8")
        initial_status = git(self.repo, "status", "--porcelain")
        candidate = self.queue.prepare(self.source_snapshot.id, self.base)
        self.assertEqual(candidate.state, "checking")
        candidate_ref = f"refs/graphsync/candidates/{self.project}/{candidate.id}"
        self.assertEqual(git(self.repo, "rev-parse", candidate_ref), candidate.candidate_sha)
        self.assertEqual(git(self.repo, "rev-parse", self.target), self.base)
        with self.assertRaisesRegex(ValueError, "state or version"):
            self.queue.publish(candidate.id, candidate.version)
        wrong_report = VerificationResult(snapshot_id=self.source_snapshot.id,
                                          checks=(CommandResult(state="exited", exit_code=0),))
        with self.assertRaisesRegex(ValueError, "exact merge candidate"):
            self.queue.record_checks(candidate.id, candidate.version, wrong_report)
        verified = self.verify(self.queue, candidate)
        approved = self.queue.approve(self.approval(verified), verified.version)
        unowned = MergeQueue(self.db, self.project, self.managed)
        with self.assertRaisesRegex(GitError, "no configured factory ownership"):
            unowned.publish(approved.id, approved.version)
        published = self.queue.publish(approved.id, approved.version)
        self.assertEqual(published.state, "published")
        self.assertEqual(git(self.repo, "rev-parse", self.target), candidate.candidate_sha)
        self.assertEqual(git(self.repo, "show", f"{self.target}:shared.py"), "ORIGIN = 'feature'")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.repo, "status", "--porcelain"), initial_status)
        self.assertIn("dirty human data", self.file.read_text(encoding="utf-8"))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.events.after()[-1].kind, "merge.published")

    def test_conflict_and_stale_target_do_not_change_refs(self):
        git(self.repo, "switch", self.target.removeprefix("refs/heads/"))
        target = self.commit("ORIGIN = 'integration'\n", "Integration change")
        git(self.repo, "switch", "main")
        stale = self.queue.prepare(self.source_snapshot.id, self.base)
        self.assertEqual(stale.state, "stale")
        blocked = self.queue.prepare(self.source_snapshot.id, target)
        self.assertEqual(blocked.state, "blocked")
        self.assertIsNone(blocked.candidate_sha)
        self.assertEqual(git(self.repo, "rev-parse", self.target), target)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

    def test_compare_and_swap_rejects_target_movement_after_claim(self):
        candidate = self.queue.prepare(self.source_snapshot.id, self.base)
        verified = self.verify(self.queue, candidate)
        approved = self.queue.approve(self.approval(verified), verified.version)
        original = self.queue._git.publish

        def move_target_then_publish(ref, candidate_sha, expected):
            git(self.repo, "update-ref", ref, self.source, expected)
            original(ref, candidate_sha, expected)

        with patch.object(self.queue._git, "publish", side_effect=move_target_then_publish):
            stale = self.queue.publish(approved.id, approved.version)
        self.assertEqual(stale.state, "stale")
        self.assertEqual(git(self.repo, "rev-parse", self.target), self.source)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.base)

    def test_reconcile_observes_completed_publication_and_active_checkouts_are_denied(self):
        candidate = self.queue.prepare(self.source_snapshot.id, self.base)
        verified = self.verify(self.queue, candidate)
        approved = self.queue.approve(self.approval(verified), verified.version)
        git(self.repo, "switch", self.target.removeprefix("refs/heads/"))
        with self.assertRaisesRegex(GitError, "checked out"):
            self.queue.publish(approved.id, approved.version)
        git(self.repo, "switch", "main")
        original = self.queue._git.publish

        def publish_then_interrupt(*args):
            original(*args)
            raise KeyboardInterrupt

        with patch.object(self.queue._git, "publish", side_effect=publish_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.queue.publish(approved.id, approved.version)
        reopened = MergeQueue(Database(self.db.path), self.project, self.managed)
        reconciled, = reopened.reconcile()
        self.assertEqual(reconciled.state, "published")
        self.assertEqual(reopened.reconcile(), ())
        self.assertEqual(git(self.repo, "rev-parse", self.target), candidate.candidate_sha)
