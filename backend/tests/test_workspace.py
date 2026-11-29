from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from app.contracts.domain import Project, Task
from app.db import Database, Run
from app.workspace.git import GitError
from app.workspace.service import BranchAdoption, WorkspaceService


def git(path, *args):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    result = run(["git", "-C", str(path), *args], env=env, capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise AssertionError(f"Git {args[0]} failed in the fixture: {result.stderr.strip()}")
    return result.stdout.strip()


class WorkspaceTest(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo = root / "project"
        self.repo.mkdir()
        self.managed = root / "managed"
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.name", "GraphSync Test")
        git(self.repo, "config", "user.email", "graphsync@example.invalid")
        (self.repo / "shared.py").write_text("VERSION = 'base'\n", encoding="utf-8")
        git(self.repo, "add", "shared.py")
        git(self.repo, "commit", "-m", "Base")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.db = Database(root / "storage.sqlite3")
        self.db.migrate()
        self.project_id, self.run_id, self.task_id = uuid4(), uuid4(), uuid4()
        with self.db.transaction(self.project_id) as repos:
            repos.projects.add(Project(id=self.project_id, repo_root=str(self.repo.resolve()),
                                       integration_ref="refs/heads/main", goal="test", policy_version=1))
            repos.runs.add(Run(id=self.run_id, project_id=self.project_id, created_at=datetime.now(timezone.utc)))
            repos.tasks.add(Task(id=self.task_id, project_id=self.project_id, run_id=self.run_id,
                                 title="Update version", acceptance=("Worktrees remain isolated",),
                                 target_ref="refs/heads/main"))
        self.manager = WorkspaceService(self.db, self.project_id, self.managed)

    def provision(self, attempt_id, adoption=None):
        return self.manager.provision(run_id=self.run_id, task_id=self.task_id,
                                      attempt_id=attempt_id, base_sha=self.head, adoption=adoption)

    def test_concurrent_branches_and_reservations_leave_dirty_human_checkout_alone(self):
        human_file = self.repo / "shared.py"
        human_file.write_text("VERSION = 'human'\n", encoding="utf-8")
        before = git(self.repo, "status", "--porcelain")
        attempts = [uuid4(), uuid4()]
        with ThreadPoolExecutor(max_workers=2) as workers:
            snapshots = list(workers.map(self.provision, attempts))
        first, second = snapshots
        self.assertNotEqual(first.ref, second.ref)
        self.assertNotEqual(first.worktree_id, second.worktree_id)
        reserved = [self.manager.reserve(snapshot.worktree_id, attempt, "shared.py")
                    for snapshot, attempt in zip(snapshots, attempts, strict=True)]
        self.assertNotEqual(reserved[0].fencing_token, reserved[1].fencing_token)
        with self.assertRaisesRegex(ValueError, "overlaps"):
            self.manager.reserve(first.worktree_id, attempts[0], "SHARED.py")
        with self.assertRaisesRegex(ValueError, "belong"):
            self.manager.reserve(first.worktree_id, attempts[1], "elsewhere.py")
        self.assertTrue(self.manager.release(reserved[0]))
        self.assertFalse(self.manager.release(reserved[0]))
        later = self.manager.reserve(first.worktree_id, attempts[0], "shared.py")
        self.assertGreater(later.fencing_token, reserved[0].fencing_token)

        def update(item):
            snapshot, label = item
            path = self.managed / str(snapshot.worktree_id) / "shared.py"
            path.write_text(f"VERSION = '{label}'\n", encoding="utf-8")
            return self.manager.refresh(snapshot.worktree_id), path.read_text(encoding="utf-8")

        with ThreadPoolExecutor(max_workers=2) as workers:
            ((left, left_data), (right, right_data)) = workers.map(update, zip(snapshots, ("A", "B"), strict=True))
        self.assertIn("'A'", left_data)
        self.assertIn("'B'", right_data)
        self.assertNotEqual(left.overlay_hash, right.overlay_hash)
        self.assertEqual(left.overlay_generation, 1)
        self.assertEqual(left, self.manager.refresh(first.worktree_id))
        self.assertEqual(before, git(self.repo, "status", "--porcelain"))
        self.assertIn("'human'", human_file.read_text(encoding="utf-8"))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)

    def test_restart_reconciles_successful_git_creation_before_database_update(self):
        with patch.object(self.manager, "refresh", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.provision(uuid4())
        with self.db.read(self.project_id) as repos:
            pending, = repos.workspaces.list()
            self.assertEqual(pending.state, "provisioning")
        reopened = WorkspaceService(Database(self.db.path), self.project_id, self.managed)
        snapshot = reopened.reconcile()[pending.id]
        self.assertEqual(snapshot.commit_sha, self.head)
        self.assertEqual(snapshot.worktree_id, pending.id)
        self.assertEqual(reopened.reconcile()[pending.id], snapshot)
        git(Path(pending.path), "switch", "--detach")
        self.assertIsNone(reopened.reconcile()[pending.id])
        with self.db.read(self.project_id) as repos:
            self.assertEqual(repos.workspaces.get(pending.id).state, "unavailable")
            self.assertEqual([event.kind for event in repos.events.after()], ["branch.head.changed"])

    def test_adoption_pins_the_approved_sha_and_refuses_checked_out_branches(self):
        with self.assertRaisesRegex(ValueError, "integration branch"):
            self.provision(uuid4(), BranchAdoption("refs/heads/main", self.head, uuid4()))
        git(self.repo, "branch", "existing")
        with self.assertRaisesRegex(ValueError, "requested base"):
            self.provision(uuid4(), BranchAdoption("refs/heads/existing", "0" * 40, uuid4()))
        adopted = self.provision(uuid4(), BranchAdoption("refs/heads/existing", self.head, uuid4()))
        self.assertEqual(adopted.ref, "refs/heads/existing")
        git(self.repo, "branch", "held")
        git(self.repo, "switch", "held")
        with self.assertRaisesRegex(GitError, "checked out elsewhere"):
            self.provision(uuid4(), BranchAdoption("refs/heads/held", self.head, uuid4()))
        self.assertEqual(git(self.repo, "branch", "--show-current"), "held")

    def test_managed_root_cannot_overlap_human_checkout(self):
        with self.assertRaisesRegex(ValueError, "overlaps"):
            WorkspaceService(self.db, self.project_id, self.repo / "workers")
