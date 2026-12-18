"""Offline service coverage plus an opt-in live local model and Docker smoke test."""

from contextlib import redirect_stdout
from io import StringIO
from hashlib import sha256
from threading import Barrier
import json
import os
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from app.agents.pool import WorkerPool, QueueCommand, manage
from app.agents import repository
from app.agents.recovery import reconcile
from app.agents.questions import Answer, UNKNOWN
from app.agents.chat import Conversation, Reply, chat
from app.agents.board import execute, HarnessCommand
from app.agents import workflow as operator
from app.agents.dispatch import Job, apply_proposal, dispatch, history, recover, _exclusive
from app.scheduler import Scheduler, SchedulerError
from app.contracts.ports import CommandResult, VerificationResult
from app.agents.release import candidate_for, publish, verify
from app.agents.local import Blocked, Replacement, check, check_suite, propose
from app.db import Database
from app.projects.models import PlanDraft, ProjectRegistration, RunRequest, TaskDraft, TaskAction
from app.projects.service import ProjectError, ProjectService

REF = "refs/heads/main"
PATH = "math.js"
TEST = "math.test.cjs"
SOURCE = "function add(a, b) { return a - b; }\nmodule.exports = add;\n"
CHECK = """const assert = require('node:assert/strict');
const add = require('./math.js');
assert.equal(add(3, 5), 8);
assert.equal(add(-7, 2), -5);
"""


class SourceSelection(unittest.TestCase):
    def test_small_inventory_and_large_file_limits(self):
        self.assertTrue(repository.small_inventory({str(i): "a" * 3000 for i in range(8)}))
        self.assertFalse(repository.small_inventory({str(i): "a" for i in range(9)}))
        self.assertFalse(repository.small_inventory({"app.js": "é" * 12500}))

    def test_node_test_reads_html_and_css_without_executing_them(self):
        files = {"index.html": "<h1>Run</h1>", "style.css": ".ok {}", "page.test.js": "test()",
                 "README.md": "manual"}
        with patch.object(repository, "local_docker"), patch.object(
                repository, "_run_check", return_value={"exit_code": 0}) as run:
            repository.check(files, {})
        payload = json.loads(run.call_args.args[1])
        self.assertEqual(payload["tests"], ["page.test.js"])
        self.assertEqual(set(payload["files"]), {"index.html", "style.css", "page.test.js"})
        self.assertEqual(payload["files"]["index.html"], files["index.html"])

    def test_data_urls_cannot_replace_the_diagnostic(self):
        output = "Error: failed on app.js\n    at data:text/javascript;base64," + "A"*9000 + ":1:23"
        failure = repository.CheckFailed("Node test", 1, output)
        self.assertIn("Error: failed on app.js", failure.diagnostic)
        self.assertNotIn("A"*256, failure.diagnostic)
        self.assertEqual(failure.log_hash, sha256(output.encode()).hexdigest())

    def test_ambiguous_or_non_statement_edits_still_rejected(self):
        for path, text in [
            ("x.js", "if(a){run()}else{run()}"),
            ("x.js", "if(a){stop();run()}"),
            ("x.js", "const msg = '{run()}'"),
            ("x.js", "/* {run()} */"),
            ("x.js", "if(a){run() }"),
            ("x.css", "if(a){run()}"),
            ("x.js", "if(a){run(1)}"),
        ]:
            with self.subTest(text=text), self.assertRaises(repository.EditMismatch):
                repository.apply_edits({path: text}, {path}, {path},
                    [repository.Edit(path=path, before="run();", after="stop();")])
        for after in ("stop()", "stop(();", "stop();}else{ok();"):
            with self.subTest(after=after), self.assertRaises(repository.EditMismatch):
                repository.apply_edits({"a.js": "if(x){run()}"}, {"a.js"}, {"a.js"},
                    [repository.Edit(path="a.js", before="run();", after=after)])

    def test_rank_keeps_complete_inventory_and_explicit_paths(self):
        terms = "title label sort filter today keyboard restore dialog navigation"
        files = {"app.js": terms, "index.html": terms, "styles.css": "label title keyboard",
                 "README.md": terms, "server.js": "listen", "sw.js": "cache", "pinned.js": "ignored"}
        order, limit = repository.rank_sources(files, terms + " .css", ["pinned.js"])
        self.assertEqual(set(order), files.keys())
        self.assertEqual(set(order[:limit]), {"pinned.js", "app.js", "index.html", "styles.css"})
        order, limit = repository.rank_sources(files, "Update README.md", [])
        self.assertEqual(order[0], "README.md")
        self.assertEqual(limit, 8)


class LocalReview(unittest.TestCase):
    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                   cwd=self.root, env=env, check=True, capture_output=True, text=True, timeout=15).stdout.strip()

    def setUp(self):
        self.enterContext(patch.dict(os.environ, GRAPHSYNC_SYSTEM1="local"))
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.root = folder / "repo"
        self.root.mkdir()
        self.git("init", "-b", "main")
        (self.root / PATH).write_text(SOURCE)
        (self.root / TEST).write_text(CHECK)
        (self.root / "extra.js").write_text(SOURCE.replace("a - b", "a + b"))
        (self.root / "extra.test.cjs").write_text(CHECK.replace("./math.js", "./extra.js"))
        self.git("add", ".")
        self.git("commit", "-m", "Base")
        self.db = Database(folder / "workspace.sqlite3")
        self.db.migrate()
        self.service = ProjectService(self.db)
        self.project = self.service.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=REF, goal="Math")).project.id
        self.task = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=self.task, title="Fix addition", acceptance=("Return the sum of a and b",),
            harness="ollama", planned_paths=(PATH, TEST)),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        started, _ = self.service.start_run(self.project, RunRequest(
            plan_id=plan.id, expected_version=approved.version), "review")
        self.scope = started.integration_snapshot
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def review(self, confirm=lambda _: True, path=PATH):
        return operator.review(self.db, self.project, self.task, path, "add", TEST, "ministral-3:3b", confirm)

    def offline(self, code=0):
        self.generate = Mock(return_value=Replacement(replacement="function add(a,b){return a+b;}"))
        self.enterContext(patch.dict(operator.ADAPTERS, ollama=self.generate))
        self.enterContext(patch.object(operator, "check", side_effect=lambda _, source, *_args: {
            "exit_code": code, "source_sha256": sha256(source).hexdigest()}))

    def jobs(self):
        task = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="More math", tasks=(TaskDraft(
            id=task, title="Rename add parameters", acceptance=("Rename parameters a and b to left and right. Return their sum.",),
            harness="ollama", planned_paths=("extra.js", "extra.test.cjs")),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "second")
        return [Job(self.task, PATH, "add", TEST), Job(task, "extra.js", "add", "extra.test.cjs")]

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live_parallel(self):
        results = dispatch(self.db, self.project, self.jobs(), "ministral-3:3b")
        self.assertTrue(all(item.get("state") == "paused" for item in results), results)
        branches = [apply_proposal(self.db, self.project, UUID(item["attempt"]), lambda _: True)
                    for item in results]
        self.assertNotEqual(branches[0].branch_ref, branches[1].branch_ref)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)

    def select_harness(self, job, harness):
        task, scope = operator.ready(self.db, self.project, job.task)
        return self.service.task_action(self.project, task.id, TaskAction(
            **scope.model_dump(), expected_version=task.version, action="set_harness", harness=harness))

    @unittest.skipUnless(os.getenv("GRAPHSYNC_HARNESS_SMOKE") == "1", "Signed-in local account clients and Docker opt-in")
    def test_live_harness_selection(self):
        jobs = self.jobs()
        self.select_harness(jobs[0], "codex")
        self.select_harness(jobs[1], "opencode")
        results = dispatch(self.db, self.project, jobs, "ministral-3:3b")
        self.assertEqual([item.get("harness") for item in results], ["codex", "opencode"], results)
        for result in results:
            reviewed = apply_proposal(self.db, self.project, UUID(result["attempt"]), lambda _: True)
            self.assertTrue(reviewed.created)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)

    def test_board_controls_bind_revision_attempt_and_digest(self):
        job = Job(self.task, PATH, "add", TEST)
        task = self.select_harness(job, "codex")
        self.offline()

        def send(action, **extra):
            command = HarnessCommand(action=action, expected_version=task.version, harness=task.harness,
                                     snapshot_id=self.scope.id, ref=REF, commit_sha=self.scope.commit_sha, **extra)
            return execute(self.db, self.project, self.task, command)

        options = send("options")
        self.assertEqual(options.model, "ChatGPT default")
        target, = options.targets
        with self.assertRaises(Blocked):
            send("run", target=target.model_copy(update={"path": "extra.js"}))
        adapter = Mock(return_value=Replacement(replacement="function add(a,b){return a+b;}"))
        with patch.dict(operator.ADAPTERS, codex=adapter):
            result = send("run", target=target)
            with self.assertRaises(Blocked):
                send("run", target=target)
        adapter.assert_called_once()
        self.generate.assert_not_called()
        task = result.task
        review = send("review")
        self.assertIn("a+b", review.patch)
        self.assertEqual(review.model, options.model)
        with self.assertRaises(Blocked):
            send("approve", attempt_id=review.attempt_id, preview_hash="wrong")
        with self.assertRaises(Blocked):
            send("reject", attempt_id=uuid4(), preview_hash=review.preview_hash)
        approved = send("approve", attempt_id=review.attempt_id, preview_hash=review.preview_hash)
        self.assertEqual(self.git("rev-parse", approved.branch), approved.commit)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        self.assertEqual(approved.task.stage, "test")

    def test_check_evidence_is_scoped_redacted_and_failed_branch_creates_repair(self):
        from app.agents.verification import VerificationService
        from app.knowledge.graph_types import IndexGraphRequest
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        service = VerificationService(self.db)
        def turn(before, after):
            return repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before=before, after=after)])
        error = {"exit_code": 7, "stdout": "expected 8 got 15", "stderr": "password=do-not-share"}
        success = {"exit_code": 0, "stdout": "Test passed", "stderr": ""}
        with patch.object(repository, "codex_json", side_effect=[
                turn("a - b", "a * b"), turn("a * b", "a + b")]), patch.object(repository, "local_docker"), \
                patch.object(repository, "_run_check", side_effect=[error, success, error]):
            result = repository.start(self.db, task, scope, None)
            review = execute(self.db, self.project, self.task, HarnessCommand(**scope.model_dump(),
                expected_version=result.version, action="review", harness="codex"))
            approval = execute(self.db, self.project, self.task, HarnessCommand(**scope.model_dump(),
                expected_version=result.version, action="approve", preview_hash=review.preview_hash,
                attempt_id=review.attempt_id, harness="codex"))
        self.assertEqual((approval.task.stage, approval.task.execution_state), ("build", "failed"))
        self.assertIn("failed", approval.verification)
        items = service.history(self.project, scope).runs
        self.assertEqual([(r.phase, r.state) for r in items], [("proposal", "passed"), ("proposal", "failed")])
        passed, failed = items
        self.assertNotEqual(passed.inputs, failed.inputs)
        self.assertEqual(failed.turn, 1)
        self.assertEqual(failed.attempt_id, review.attempt_id)
        step, = failed.steps
        self.assertEqual(step.exit_code, 7)
        self.assertTrue(step.redacted)
        self.assertNotIn("do-not-share", failed.model_dump_json())
        log = service.artifact(self.project, scope, failed.id, step.artifact_id)
        self.assertIn("expected 8 got 15", log.content)
        self.assertNotIn("do-not-share", log.content)
        pin = next(s for s in self.service.branches(self.project).snapshots if s.ref == approval.branch)
        branch = IndexGraphRequest(snapshot_id=pin.id, ref=pin.ref, commit_sha=pin.commit_sha)
        actual, = VerificationService(Database(self.db.path)).history(self.project, branch).runs
        self.assertEqual((actual.phase, actual.state, actual.steps[0].exit_code), ("branch", "failed", 7))
        for request, run, artifact in [(branch, failed.id, step.artifact_id), (scope, passed.id, step.artifact_id),
                                       (scope, failed.id, uuid4())]:
            with self.assertRaises(ProjectError) as denied:
                service.artifact(self.project, request, run, artifact)
            self.assertEqual(denied.exception.status, 404)
        with self.assertRaises(ProjectError):
            service.history(self.project, scope.model_copy(update={"ref": approval.branch}))

    def test_branch_failure_option_queues_one_repair_with_safe_diagnostic(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, task.id)
        def send(action, version, **fields):
            return execute(self.db, self.project, task.id, HarnessCommand(**scope.model_dump(),
                expected_version=version, action=action, harness="codex", **fields))

        turn = repository.WorkerTurn(question="", reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="a + b")])
        error = {"exit_code": 8, "stdout": "expected sum after branch check", "stderr": "password=do-not-share"}
        with patch.object(repository, "codex_json", return_value=turn), patch.object(repository, "local_docker"), \
                patch.object(repository, "_run_check", side_effect=[{"exit_code": 0}, error]):
            result = repository.start(self.db, task, scope, None)
            review = send("review", result.version)
            queued = send("approve", result.version, preview_hash=review.preview_hash,
                          attempt_id=review.attempt_id, repair_on_failure=True)
        self.assertEqual((queued.task.stage, queued.task.execution_state), ("build", "ready"))
        self.assertIn("repair", queued.repair_notice.lower())
        with self.assertRaises(Blocked):
            send("repair", queued.task.version, attempt_id=review.attempt_id)
        with self.db.read(self.project) as repos:
            ticket, = repos.workers.queue()
            self.assertEqual(ticket.task_id, task.id)
            self.assertIsNotNone(repos.local_outputs.get(review.attempt_id))
        pool = WorkerPool(self.db)
        self.addCleanup(pool.close)
        with patch.object(repository, "codex_json", return_value=turn) as model, patch.object(
                repository, "local_docker"), patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            pool.tick()
            future, = pool.jobs.values()
            future.result(timeout=30)
        self.assertIn("expected sum after branch check", model.call_args.args[2]["feedback"])
        self.assertNotIn("do-not-share", str(model.call_args.args))
        with self.db.read(self.project) as repos:
            self.assertEqual(len(repos.attempts.for_task(task.id)), 2)
            self.assertNotEqual(repos.attempts.latest(task.id).id, review.attempt_id)
            self.assertEqual(repos.tasks.get(task.id).blocker, "Checked proposal awaiting local review")
            self.assertFalse(repos.workers.queue())

    def test_review_repair_respects_attempt_budget_and_leaves_the_failure_visible(self):
        key = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Fix", max_attempts=1, tasks=(
            TaskDraft(id=key, title="Sum", acceptance=("Return a plus b",)),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "bounded")
        task, scope = operator.ready(self.db, self.project, key)
        def send(action, version, **fields):
            return execute(self.db, self.project, key, HarnessCommand(**scope.model_dump(),
                expected_version=version, action=action, harness="codex", **fields))

        turn = repository.WorkerTurn(question="", reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="a + b")])
        with patch.object(repository, "codex_json", return_value=turn), patch.object(repository, "local_docker"), \
                patch.object(repository, "_run_check", side_effect=[{"exit_code": 0}, {"exit_code": 1}]):
            result = repository.start(self.db, task, scope, None)
            review = send("review", result.version)
            failed = send("approve", result.version, preview_hash=review.preview_hash,
                          attempt_id=review.attempt_id, repair_on_failure=True)
        self.assertIn("attempts", failed.repair_notice)
        self.assertEqual(failed.task.execution_state, "failed")
        self.assertTrue(failed.branch)
        with self.assertRaises(SchedulerError) as denied:
            send("repair", failed.task.version, attempt_id=review.attempt_id)
        self.assertEqual(denied.exception.code, "retry_budget_exhausted")
        with self.db.read(self.project) as repos:
            self.assertFalse(repos.workers.queue())
            self.assertEqual(len(repos.attempts.for_task(key)), 1)

    def test_scoped_graph_turn_has_no_extra_tool_or_unrelated_source(self):
        # Both files define the same function. Only the selected excerpt may appear.
        key = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=key, title="Fix calculate", acceptance=("Correct subtraction",), harness="codex"),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "scope")
        task, scope = operator.ready(self.db, self.project, key)
        with patch.object(repository.retrieval, "select", return_value=({PATH: [[1, 1]]}, {})), \
                patch.object(repository, "codex_json", return_value=repository.Turn(reads=["extra.js"], edits=[])) as model:
            result = repository.start(self.db, task, scope, None)
        model.assert_called_once()
        context = model.call_args.args[2]
        self.assertIsNone(model.call_args.kwargs["session"].read_source)
        self.assertEqual(context["inventory"], [PATH])
        self.assertEqual(list(context["files"]), [PATH])
        self.assertEqual(context["files"][PATH].splitlines(), SOURCE.splitlines()[:1])
        self.assertEqual(context["spans"], {PATH: [[1, 1]]})
        self.assertEqual(result.execution_state, "failed")
        self.assertIn("path denied", result.blocker.lower())

    def test_repository_without_paths_and_multi_file_review(self):
        job = Job(uuid4(), PATH, "add", TEST)
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=job.task, title="Fix addition", acceptance=("Sum a and b",), harness="codex"),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "auto")
        task, scope = operator.ready(self.db, self.project, job.task)
        def send(action, **kwargs):
            return execute(self.db, self.project, job.task, HarnessCommand(
                **scope.model_dump(), expected_version=task.version, harness="codex", action=action, **kwargs))

        edit = repository.Edit(path=PATH, before="a - b", after="a + b")
        new = repository.Edit(path="docs/math.md", before="", after="Addition returns the sum.")
        with patch.object(repository, "codex_json", side_effect=[
                repository.Turn(reads=[PATH], edits=[]), repository.Turn(reads=[], edits=[edit, new])]), \
                patch.object(repository, "local_docker"), patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            task = send("repository").task
        self.assertEqual(task.execution_state, "paused", task.blocker)
        review = send("review")
        self.assertIn("docs/math.md", review.patch)
        self.assertIn(TEST, review.tests)
        with self.assertRaises(Blocked):
            send("approve", attempt_id=review.attempt_id, preview_hash="bad")
        with patch.object(repository, "local_docker"), patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            result = send("approve", attempt_id=review.attempt_id, preview_hash=review.preview_hash)
        self.assertEqual(result.task.execution_state, "completed", result.verification)
        task = result.task
        self.assertEqual(send("output").commit, result.commit)
        with self.assertRaises(Blocked):
            send("candidate", attempt_id=review.attempt_id)
        self.assertIn("a + b", self.git("show", result.branch + ":math.js"))
        self.assertIn("sum", self.git("show", result.branch + ":docs/math.md"))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)

    @unittest.skipUnless(os.getenv("GRAPHSYNC_REPAIR_SMOKE") == "1", "Codex account and Docker opt-in")
    def test_live_repair_of_forced_failure(self):
        os.environ["GRAPHSYNC_SYSTEM1"] = "codex"
        manifest = {"name": "math-board", "version": "1.0.0", "dependencies": {"is-number": "7.0.0"},
                    "scripts": {"build": "node --check math.js", "test": "node --test"}}
        (self.root / "package.json").write_text(json.dumps(manifest))
        (self.root / TEST).write_text("require('node:assert')(require('is-number')(7));\n" + CHECK)
        self.git("add", ".")
        self.git("commit", "-m", "Project scripts")
        task_id = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Addition", tasks=(TaskDraft(
            id=task_id, title="Fix the add function in math.js", acceptance=("Return the sum of a and b.",),
            harness="codex"),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "repair")
        task, scope = operator.ready(self.db, self.project, task_id)
        live = repository.codex_json
        first = repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before="a - b", after="a * b")])

        def inject(response, instructions, context, **kwargs):
            proposal = live(response, instructions, context, **kwargs)
            # Corrupt only the first candidate after a genuine provider turn.
            return proposal if context["feedback"] else first

        with patch.object(repository, "codex_json", side_effect=inject) as client:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        self.assertIn("npm test failed", client.call_args_list[1].args[-1]["feedback"])
        review = execute(self.db, self.project, task_id, HarnessCommand(**scope.model_dump(),
                         expected_version=result.version, action="review", harness="codex"))
        self.assertGreaterEqual(review.repairs, 1)
        self.assertGreaterEqual(review.session_turns, 2)
        self.assertIn("inventory", client.call_args_list[0].args[-1])
        self.assertNotIn("inventory", client.call_args_list[1].args[-1])
        self.assertEqual(review.routing[0].phase, "work")
        self.assertEqual(review.routing[1].phase, "repair")
        self.assertTrue(all(t.mode == "model" and t.model for t in review.routing), review.routing)
        session = client.call_args_list[0].kwargs["session"]
        self.assertTrue(all(call.kwargs["session"] is session for call in client.call_args_list))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.attempts.get(review.attempt_id).session_id, session.thread_id)
        self.assertEqual(len(review.commands), 2)
        from app.agents.verification import VerificationService
        from app.knowledge.graph_types import IndexGraphRequest
        evidence = VerificationService(self.db)
        history = evidence.history(self.project, scope)
        self.assertEqual(history.runs[-1].state, "failed")
        self.assertEqual(history.runs[0].state, "passed")
        self.assertEqual([s.kind for s in history.runs[0].steps], ["build", "test"])
        self.assertNotEqual(history.runs[-1].inputs, history.runs[0].inputs)
        failed = history.runs[-1]
        log = evidence.artifact(self.project, scope, failed.id, failed.steps[1].artifact_id)
        self.assertIn("AssertionError", log.content)
        approved = execute(self.db, self.project, task_id, HarnessCommand(**scope.model_dump(),
            expected_version=result.version, action="approve", harness="codex",
            attempt_id=review.attempt_id, preview_hash=review.preview_hash))
        self.assertEqual(approved.task.execution_state, "completed", approved.verification)
        pin = next(s for s in self.service.branches(self.project).snapshots if s.ref == approved.branch)
        command = IndexGraphRequest(snapshot_id=pin.id, ref=pin.ref, commit_sha=pin.commit_sha)
        linked, = evidence.history(self.project, command).runs
        self.assertEqual(linked.reused_from, history.runs[0].id)
        self.assertEqual(linked.inputs, history.runs[0].inputs)
        self.assertIn("pass", evidence.artifact(self.project, command, linked.id, linked.steps[1].artifact_id).content)
        self.assertEqual(self.git("rev-parse", "HEAD"), scope.commit_sha)

    def worker_plan(self, count=2):
        tasks = []
        for n in range(count):
            self.git("branch", f"work-{n}")
            tasks.append(TaskDraft(id=uuid4(), harness="codex", title=f"Fix addition in math.js for example {n}",
                                   acceptance=("Return the sum of a and b in add. Preserve the public API.",),
                                   target_ref=f"refs/heads/work-{n}"))
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Independent work", tasks=tuple(tasks)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        started, _ = self.service.start_run(self.project, RunRequest(
            plan_id=plan.id, expected_version=approved.version), "pool")
        return started.tasks

    def queue(self, action="inspect", expected=None, all_branches=True):
        return manage(self.db, self.project, QueueCommand(snapshot_id=self.scope.id, ref=REF,
            commit_sha=self.scope.commit_sha, action=action, expected=expected, all_branches=all_branches))

    def test_approved_requirements_only_follow_their_pinned_branch(self):
        from app.knowledge.decisions import FactService
        service = FactService(self.db)
        for task in self.worker_plan():
            _, scope = operator.ready(self.db, self.project, task.id)
            requirement, = service.get(self.project, scope).facts
            self.assertEqual(requirement.predicate, "intent.requirement")
            self.assertEqual(requirement.task_id, task.id)
            self.assertEqual(requirement.status, "verified")
            self.assertEqual(requirement.topic, task.title)
            self.assertIn(task.acceptance[0], requirement.text)
            with self.db.read(self.project) as repos:
                self.assertEqual(repos.evidence.get(requirement.evidence_id).snapshot_id, scope.snapshot_id)

    def test_pool_withdrawal_pauses_and_expiry(self):
        tasks = self.worker_plan()
        self.queue("schedule", self.queue().revision)
        first = tasks[0]
        Scheduler(self.db).control(self.project, first.id, "pause", expected_version=first.version)
        with self.db.read(self.project) as repos:
            ticket, = repos.workers.queue()
            self.assertNotEqual(ticket.task_id, first.id)
        with patch("app.agents.pool.time", return_value=ticket.expires + 1):
            self.assertEqual(self.queue().items[0].status, "blocked")
        with patch("app.db.workers.time", return_value=ticket.expires + 1):
            with self.db.read(self.project) as repos:
                self.assertFalse(repos.workers.approved(ticket.task_id, ticket.ticket))
        self.queue("clear", self.queue().revision)
        self.assertEqual(self.queue().items[0].status, "available")

    def test_worker_context_refreshes_after_a_scoped_decision_without_claiming_model_compliance(self):
        from app.knowledge.decisions import Decision, FactService
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        facts = FactService(self.db)
        sent, states = [], []
        def inspect():
            with self.db.read(self.project) as repos:
                return repos.contexts.recent(scope.snapshot_id)
        def choose(ref, text, previous=None):
            return facts.decide(self.project, Decision(**ref.model_dump(), topic="Example format",
                text=text, previous_id=previous))
        first = next(f for f in choose(scope, "Keep the filename.").facts if f.predicate == "intent.decision")
        def run_turn(*args, session):
            sent.append(args[2]["knowledge"])
            states.append(inspect()[0].status)
            session.thread_id = session.thread_id or str(uuid4())
            session.persist(False)
            session.turn_id = str(uuid4())
            session.persist(True)
            session.persist(True)
            states.append(inspect()[0].status)
            if len(sent) == 1:
                choose(type(scope)(snapshot_id=self.scope.id, ref=REF, commit_sha=self.scope.commit_sha),
                       "This decision belongs only to main.")
                states.append(inspect()[0].status)
                choose(scope, "Keep the filename and public API.", first.id)
                states.append(inspect()[0].status)
            return repository.WorkerTurn(question="", reads=[], edits=[
                repository.Edit(path=PATH, before="a - b", after="a * b" if len(sent) == 1 else "a + b")])
        with patch.object(repository, "codex_json", side_effect=run_turn), patch.object(
                repository, "project_suite", return_value=(["npm test"], [{"exit_code": 0}])) as checks:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        self.assertEqual(states, ["pending", "accepted", "accepted", "invalidated", "pending", "accepted"])
        self.assertEqual(len(sent), 2)
        self.assertIn("Keep the filename.", str(sent[0]))
        self.assertTrue(any(item["kind"] == "semantic" for item in sent[0]["changed"]))
        self.assertNotIn("only to main", str(sent))
        self.assertNotIn("Keep the filename.", str(sent[1]))
        self.assertIn("Keep the filename and public API.", str(sent[1]))
        self.assertIn(str(first.id), sent[1]["removed"])
        self.assertEqual(sent[1]["base"], sent[0]["revision"])
        self.assertEqual(checks.call_count, 1)
        latest, prior = inspect()
        self.assertEqual((latest.status, prior.status), ("returned", "invalidated"))
        self.assertEqual(latest.previous_id, prior.id)
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.attempts.get(latest.attempt_id).context_manifest_id, latest.id)
            events = [e for e in repos.events.after() if e.kind.startswith("context.")]
            self.assertEqual(len([e for e in events if e.kind == "context.delivered"]), 2)
            self.assertEqual(len([e for e in events if e.kind == "context.invalidated"]), 1)
            self.assertNotIn("public API", str(events))
            self.assertEqual(repos.contexts.recent(self.scope.id), ())

    def test_recovered_response_uses_only_confirmed_delivery_and_new_requirements_block_stale_approval(self):
        from app.knowledge.decisions import FactService, Decision
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        def disconnect(*args, session):
            session.thread_id, session.turn_id = str(uuid4()), str(uuid4())
            session.persist(True)
            raise repository.Disconnected("lost response after submission")
        with patch.object(repository, "codex_json", side_effect=disconnect):
            self.assertEqual(repository.start(self.db, task, scope, None).execution_state, "running")
        with self.db.read(self.project) as repos:
            accepted, = repos.contexts.recent(scope.snapshot_id)
            self.assertEqual(accepted.status, "accepted")
        fresh = Database(self.db.path)
        pool = WorkerPool(fresh)
        self.addCleanup(pool.close)
        def saved(*args, session):
            session.thread_id, session.turn_id = session.resume["thread"], session.resume["turn_id"]
            session.replayed = True
            return repository.WorkerTurn(question="", reads=[], edits=[
                repository.Edit(path=PATH, before="a - b", after="a + b")])
        with patch.object(repository, "codex_json", side_effect=saved), patch.object(
                repository, "local_docker"), patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            pool.tick()
            job, = pool.jobs.values()
            job.result(timeout=30)
        with fresh.read(self.project) as repos:
            paused = repos.tasks.get(task.id)
            self.assertEqual(paused.execution_state, "paused", paused.blocker)
            returned, = repos.contexts.recent(scope.snapshot_id)
            self.assertEqual(returned.id, accepted.id)
            self.assertEqual(returned.status, "returned")
        def command(action, **kwargs):
            return execute(fresh, self.project, task.id, HarnessCommand(**scope.model_dump(), harness="codex",
                action=action, expected_version=paused.version, **kwargs))
        review = command("review")
        FactService(fresh).decide(self.project, Decision(**scope.model_dump(), topic="Return type",
                                       text="Return a decimal."))
        with self.assertRaisesRegex(Blocked, "requirements changed"):
            command("approve", attempt_id=review.attempt_id, preview_hash=review.preview_hash)
        self.assertFalse(self.git("for-each-ref", "refs/heads/factory/edits/"))

    def test_native_grant_tracks_disclosure_and_revocation(self):
        # Exercise the on-demand tool path, which small complete inventories omit.
        self.enterContext(patch.object(repository, "small_inventory", return_value=False))
        from app.agents.access import AccessCommand, manage_access

        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        def access(action="inspect", **kwargs):
            return manage_access(self.db, self.project, AccessCommand(**scope.model_dump(), action=action, **kwargs))
        def run_turn(*args, session):
            grant, = access().grants
            self.assertIn("read-source", grant.selected)
            self.assertIn("read-source", grant.granted)
            self.assertFalse(grant.exposed)
            session.thread_id, session.turn_id = str(uuid4()), str(uuid4())
            session.persist(True)
            self.assertIn("read-source", access().grants[0].exposed)
            self.assertEqual(session.read_source({"path": PATH}).splitlines(), SOURCE.splitlines())
            self.assertEqual(access().grants[0].reads, 1)
            with self.assertRaises(Blocked):
                manage_access(self.db, self.project, AccessCommand(snapshot_id=self.scope.id,
                    ref=REF, commit_sha=self.scope.commit_sha, action="revoke", grant_id=grant.id))
            access("revoke", grant_id=grant.id)
            return session.read_source({"path": PATH})
        with patch.object(repository, "codex_json", side_effect=run_turn):
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "failed")
        self.assertIn("revoked", result.blocker)
        view = access()
        grant, = view.grants
        self.assertEqual(grant.status, "revoked")
        self.assertEqual(grant.reads, 1)
        self.assertIn("grant_revoked", grant.denials)
        for private in (SOURCE, "token_hash", "credential", str(self.root)):
            self.assertNotIn(private, view.model_dump_json())

    def test_operator_narrows_worker_access_and_invalidates_prior_queue(self):
        from app.agents.access import AccessCommand, RepositoryLimits, manage_access
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        self.queue("schedule", self.queue().revision)
        def update(version):
            return manage_access(self.db, self.project, AccessCommand(**scope.model_dump(), action="update",
                expected_version=version, limits=RepositoryLimits(extra_reads=0, skills=False, minutes=10)))
        self.assertEqual(update(1).version, 2)
        self.assertEqual(self.queue().items[0].status, "available")
        with self.assertRaises(Blocked):
            update(1)

        def run_turn(*args, session):
            self.assertIsNone(session.read_source)
            with self.assertRaises(Blocked):
                update(2)
            return repository.Turn(reads=[PATH], edits=[])
        with patch.object(repository, "codex_json", side_effect=run_turn):
            result = repository.start(self.db, task, scope, None)
        self.assertIn("capability denied", result.blocker)
        view = manage_access(self.db, self.project, AccessCommand(**scope.model_dump(), action="inspect"))
        grant, = view.grants
        self.assertEqual(grant.granted, ("repository-context",))
        self.assertEqual(grant.denials, ("capability_denied",))
        self.assertEqual(grant.status, "closed")
        self.assertEqual(grant.policy_version, 2)

    def test_revoked_checkpoint_cannot_reconnect_or_issue_fresh_access(self):
        from app.agents.access import AccessCommand, manage_access
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        def disconnected(*args, session):
            session.thread_id, session.turn_id = str(uuid4()), str(uuid4())
            session.persist(True)
            raise repository.Disconnected("fixture")
        with patch.object(repository, "codex_json", side_effect=disconnected):
            self.assertEqual(repository.start(self.db, task, scope, None).execution_state, "running")
        inspect = AccessCommand(**scope.model_dump(), action="inspect")
        grant, = manage_access(self.db, self.project, inspect).grants
        manage_access(self.db, self.project, AccessCommand(**scope.model_dump(), action="revoke", grant_id=grant.id))
        fresh = Database(self.db.path)
        pool = WorkerPool(fresh)
        self.addCleanup(pool.close)
        with patch.object(repository, "codex_json") as client:
            pool.tick()
            for job in pool.jobs.values():
                job.result(timeout=12)
            client.assert_not_called()
        saved, = manage_access(fresh, self.project, inspect).grants
        self.assertEqual((saved.id, saved.status), (grant.id, "revoked"))
        with fresh.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(task.id).execution_state, "failed")
            self.assertIsNone(repos.workers.load(grant.attempt))

    def test_worker_grant_expiry_and_protected_path_denials(self):
        # Exercise the on-demand tool path, which small complete inventories omit.
        self.enterContext(patch.object(repository, "small_inventory", return_value=False))
        from app.agents.access import AccessCommand, manage_access

        tasks = self.worker_plan(2)
        for task, expected in zip(tasks, ("path_denied", "grant_expired")):
            _, scope = operator.ready(self.db, self.project, task.id)
            inspect = AccessCommand(**scope.model_dump(), action="inspect")
            def run_turn(*args, session):
                grant, = manage_access(self.db, self.project, inspect).grants
                if expected == "path_denied":
                    return session.read_source({"path": "../.env"})
                with patch("app.agents.access.now", return_value=grant.expires_at):
                    return session.read_source({"path": PATH})
            with patch.object(repository, "codex_json", side_effect=run_turn):
                result = repository.start(self.db, task, scope, None)
            self.assertEqual(result.execution_state, "failed")
            grant, = manage_access(self.db, self.project, inspect).grants
            self.assertEqual((grant.reads, grant.denials), (0, (expected,)))

    def ask_worker(self):
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        def ask(*args, session):
            session.thread_id, session.turn_id = str(uuid4()), str(uuid4())
            session.persist(True)
            return repository.WorkerTurn(reads=[], edits=[], question="Which operation?")
        with patch.object(repository, "codex_json", side_effect=ask):
            paused = repository.start(self.db, task, scope, None)
        self.assertEqual(paused.blocker, repository.AWAITING)
        self.assertEqual(self.queue().items[0].status, "question")
        def send(action, **kwargs):
            return execute(self.db, self.project, task.id, HarnessCommand(
                **scope.model_dump(), action=action, harness="codex", expected_version=paused.version, **kwargs))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.workers.occupied(), 0)
        return send

    def test_workforce_only_lists_scoped_worker_questions_and_sanitized_receipts(self):
        from app.agents.workforce import workforce
        from app.knowledge.graph_types import IndexGraphRequest
        send = self.ask_worker()
        output = send("output")
        main = IndexGraphRequest(snapshot_id=self.scope.id, commit_sha=self.scope.commit_sha, ref=self.scope.ref)
        self.assertFalse(workforce(self.db, self.project, main).workers)
        with self.db.read(self.project) as repos:
            attempt = repos.attempts.get(output.attempt_id)
            scope = repos.snapshots.get(attempt.snapshot_id)
            saved = repos.workers.load(attempt.id)
        request = IndexGraphRequest(snapshot_id=scope.id, commit_sha=scope.commit_sha, ref=scope.ref)
        detail, = workforce(self.db, self.project, request).workers
        self.assertEqual(detail.question, "Which operation?")
        self.assertEqual(detail.phase, "question")
        self.assertEqual(detail.attempt_id, attempt.id)
        self.assertEqual(detail.version, output.task.version)
        self.assertEqual(detail.receipts[0].status, "returned")
        self.assertEqual(detail.access.id, detail.receipts[0].grant_id)
        self.assertEqual(detail.routing[0].phase, "work")
        self.assertIsNone(detail.provider_tokens)
        self.assertNotIn(saved["thread"], detail.model_dump_json())
        self.assertNotIn("a - b", detail.model_dump_json())
        self.assertNotIn("feedback", detail.model_dump_json())
        self.assertNotIn("identity", detail.model_dump_json())
        with self.assertRaises(ProjectError):
            workforce(self.db, self.project, request.model_copy(update={"snapshot_id": main.snapshot_id}))
        send("answer", answer="Add", attempt_id=attempt.id)
        updated, = workforce(self.db, self.project, request).workers
        self.assertIsNone(updated.question)
        self.assertEqual(updated.phase, "recovering")
        self.assertEqual(updated.receipts[0].status, "invalidated")

    def test_clarification_resumes_exact_session(self):
        send = self.ask_worker()
        reconcile(self.db)
        output = send("output")
        self.assertEqual(output.question, "Which operation?")
        attempt = output.attempt_id
        for key, text in [(uuid4(), "Add"), (attempt, "   "), (attempt, "password=very-secret-password")]:
            with self.assertRaises(Blocked):
                send("answer", answer=text, attempt_id=key)
        with patch("app.db.workers.Workers.occupied", return_value=3), self.assertRaises(SchedulerError):
            send("answer", answer="Add", attempt_id=attempt)
        with self.db.read(self.project) as repos:
            saved = repos.workers.load(attempt)
            self.assertEqual(saved["question"], output.question)
        running = send("answer", answer="Add", attempt_id=attempt).task
        self.assertEqual(running.execution_state, "running")
        with self.assertRaises(Blocked):
            send("answer", answer="Subtract", attempt_id=attempt)
        pool = WorkerPool(Database(self.db.path))
        self.addCleanup(pool.close)
        reply = repository.WorkerTurn(question="", reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="a + b")])
        def respond(*args, session):
            session.thread_id, session.turn_id = session.resume["thread"], str(uuid4())
            session.persist(True)
            return reply

        with patch.object(repository, "codex_json", side_effect=respond) as model, patch.object(
                repository, "local_docker"), patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            pool.tick()
            job, = pool.jobs.values()
            job.result(timeout=15)
        self.assertEqual(model.call_args.args[2]["operator_decision"]["answer"], "Add")
        resume = model.call_args.kwargs["session"].resume
        self.assertEqual(resume["thread"], saved["thread"])
        self.assertFalse(resume["pending"])
        self.assertEqual(resume["turn"], 1)
        with self.db.read(self.project) as repos:
            self.assertIsNone(repos.workers.load(attempt))
            from app.knowledge.decisions import effective
            self.assertFalse(any(f.predicate == "intent.clarification" for f in effective(repos, self.scope).facts))
            branch = repos.snapshots.get(repos.attempts.get(attempt).snapshot_id)
            answer, = (f for f in effective(repos, branch).facts if f.predicate == "intent.clarification")
            self.assertEqual((answer.topic, answer.text, answer.attempt_id), ("Which operation?", "Add", attempt))
            self.assertEqual(repos.tasks.get(running.id).blocker, "Checked proposal awaiting local review")
            receipts = repos.contexts.for_attempt(attempt)
            self.assertEqual(len(receipts), 2)
            self.assertEqual({r.turn: r.status for r in receipts}, {1: "invalidated", 2: "returned"})
            self.assertTrue(all(r.returned_at for r in receipts))

    def test_unanswered_question_expires_without_holding_managed_branch(self):
        send = self.ask_worker()
        output = send("output")
        pool = WorkerPool(self.db)
        self.addCleanup(pool.close)
        with patch("app.agents.pool.time", return_value=output.answer_until + 1):
            pool.tick()
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(output.task.id).execution_state, "failed")
            self.assertIsNone(repos.workers.load(output.attempt_id))

    def test_clarification_expiration_and_dismissal(self):
        send = self.ask_worker()
        output = send("output")
        with patch("app.agents.board.time", return_value=output.answer_until), self.assertRaises(Blocked):
            send("answer", answer="Add", attempt_id=output.attempt_id)
        self.assertEqual(send("dismiss", attempt_id=output.attempt_id).task.execution_state, "failed")
        with self.db.read(self.project) as repos:
            self.assertIsNone(repos.workers.load(output.attempt_id))

    def test_pool_recovery_rechecks_snapshot_before_calling_codex(self):
        task, = self.worker_plan(1)
        _, scope = operator.ready(self.db, self.project, task.id)
        def disconnect(*args, session):
            session.thread_id = str(uuid4())
            session.persist(True)
            raise repository.Disconnected("offline test")
        with patch.object(repository, "codex_json", side_effect=disconnect):
            running = repository.start(self.db, task, scope, None)
        self.assertEqual(running.execution_state, "running", running.blocker)
        with self.db.read(self.project) as repos:
            pending, = repos.contexts.recent(scope.snapshot_id)
            self.assertEqual(pending.status, "pending")
            self.assertIsNone(pending.accepted_at)
        self.git("commit", "--allow-empty", "-m", "Independent change")
        self.git("update-ref", scope.ref, "HEAD", scope.commit_sha)
        pool = WorkerPool(self.db)
        self.addCleanup(pool.close)
        with patch.object(repository, "codex_json") as client:
            pool.tick()
            for job in pool.jobs.values():
                job.result(timeout=10)
            client.assert_not_called()
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(task.id).execution_state, "failed")
            attempt, = repos.attempts.for_task(task.id)
            self.assertIsNone(repos.workers.load(attempt.id))

    def test_pool_tickets_and_concurrency(self):
        tasks = self.worker_plan(3)
        self.assertFalse(self.queue(all_branches=False).items)
        initial = self.queue()
        approved = self.queue("schedule", initial.revision)
        with self.assertRaises(Blocked):
            self.queue("schedule", initial.revision)
        with self.db.read(self.project) as repos:
            ticket = repos.workers.queue()[0]
        self.queue("clear", approved.revision)
        with self.db.read(self.project) as repos:
            self.assertFalse(repos.workers.approved(ticket.task_id, ticket.ticket))
        self.queue("schedule", self.queue().revision)
        pool = WorkerPool(Database(self.db.path))
        self.addCleanup(pool.close)
        barrier = Barrier(2)
        first = []
        def concurrent(*args, **kwargs):
            first.append(args[2]["task"])
            if len(first) <= 2:
                barrier.wait(timeout=20)
            return repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before="a - b", after="a + b")])
        with patch.object(repository, "codex_json", side_effect=concurrent), patch.object(repository, "local_docker"),                 patch.object(repository, "_run_check", return_value={"exit_code": 0}):
            for size in (2, 1):
                pool.tick()
                self.assertEqual(len(pool.jobs), size)
                for job in pool.jobs.values():
                    job.result(timeout=45)
        with self.db.read(self.project) as repos:
            self.assertFalse(repos.workers.queue())
            for task in tasks:
                self.assertEqual(repos.tasks.get(task.id).execution_state, "paused")
                attempt, = repos.attempts.for_task(task.id)
                self.assertEqual(repos.snapshots.get(attempt.snapshot_id).ref, task.target_ref)
        self.assertEqual(len(set(first)), 3)

    @unittest.skipUnless(os.getenv("GRAPHSYNC_POOL_SMOKE") == "1", "Signed-in Codex and Docker opt-in")
    def test_pool_live_parallel_and_native_recovery(self):
        tasks = self.worker_plan()
        self.queue("schedule", self.queue().revision)
        pool = WorkerPool(self.db)
        self.addCleanup(pool.close)
        live = repository.codex_json
        barrier, disconnected = Barrier(2), []
        def drop_after_result(response, instructions, context, **kwargs):
            if not kwargs["session"].thread_id:
                barrier.wait(timeout=45)
            turn = live(response, instructions, context, **kwargs)
            if not disconnected:
                disconnected.append(kwargs["session"].thread_id)
                raise repository.Disconnected("simulated disconnect after native turn")
            return turn
        with patch.object(repository, "codex_json", side_effect=drop_after_result):
            pool.tick()
            self.assertEqual(len(pool.jobs), 2)
            for job in pool.jobs.values():
                job.result(timeout=360)
        pool.close()
        fresh = Database(self.db.path)
        reconcile(fresh)
        resumed = WorkerPool(fresh)
        self.addCleanup(resumed.close)
        resumed.tick()
        self.assertEqual(len(resumed.jobs), 1)
        for job in resumed.jobs.values():
            job.result(timeout=360)
        with fresh.read(self.project) as repos:
            sessions = set()
            for t in tasks:
                task = repos.tasks.get(t.id)
                self.assertEqual(task.execution_state, "paused", task.blocker)
                attempt, = repos.attempts.for_task(t.id)
                sessions.add(attempt.session_id)
                self.assertIsNone(repos.workers.load(attempt.id))
                pin = repos.snapshots.get(attempt.snapshot_id)
                self.assertEqual(pin.ref, task.target_ref)
                receipts = repos.contexts.recent(pin.id)
                self.assertTrue(receipts)
                self.assertEqual(receipts[0].id, attempt.context_manifest_id)
                self.assertEqual({c.status for c in receipts}, {"returned"})
                self.assertEqual(len(receipts), len({c.provider_turn for c in receipts}))
                self.assertTrue(all(c.accepted_at and c.returned_at and c.attempt_id == attempt.id
                                    and c.evidence for c in receipts))
                review = execute(fresh, self.project, t.id, HarnessCommand(snapshot_id=pin.id, ref=pin.ref,
                    commit_sha=pin.commit_sha, expected_version=task.version, action="review", harness="codex"))
                self.assertIn("math.js", review.patch)
                self.assertEqual(review.resumes, int(attempt.session_id in disconnected))
            self.assertEqual(len(sessions), 2)
            self.assertIn(disconnected[0], sessions)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)

    def test_managed_parallel_tasks_merge_successive_verified_targets(self):
        self.parallel_integration()

    def test_parallel_conflict_remains_blocked_for_a_repair(self):
        self.parallel_integration(conflict=True)

    def test_clean_git_merge_cannot_publish_unreviewed_content_in_a_shared_file(self):
        self.parallel_integration(overlap=True)

    @unittest.skipUnless(os.getenv("GRAPHSYNC_MANAGED_SMOKE") == "1", "Signed-in Codex and Docker opt-in")
    def test_signed_in_parallel_managed_tasks(self):
        self.parallel_integration(live=True)

    def parallel_integration(self, *, conflict=False, overlap=False, live=False):
        shared = "// multiply here\n" + "".join(f"// line {n}\n" for n in range(12)) + "// subtract here\n"
        (self.root / PATH).write_text(SOURCE.replace("a - b", "a + b") + (shared if overlap else ""))
        self.git("add", PATH)
        self.git("commit", "-m", "Green baseline")
        initial = self.git("rev-parse", "HEAD")
        db = Database(self.root.parent / "parallel.sqlite3")
        db.migrate()
        service = ProjectService(db)
        project = service.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=REF, goal="Arithmetic", managed_integration=True)).project
        target = project.integration_ref
        a, b, child = uuid4(), uuid4(), uuid4()
        drafts = (
            TaskDraft(id=a, title="Multiply integers", harness="codex", acceptance=(
                "Create multiply.js exporting a CommonJS function that returns the product of two numbers. "
                "Add focused tests in multiply.test.cjs. Leave other files alone.",)),
            TaskDraft(id=b, title="Subtract integers", harness="codex", acceptance=(
                "Create subtract.js exporting a CommonJS function that subtracts the second number from the first. "
                "Add focused tests in subtract.test.cjs. Leave other files alone.",)),
            TaskDraft(id=child, title="Document arithmetic", harness="codex", dependency_ids=(a, b),
                      acceptance=("Add docs/arithmetic.md explaining the new modules.",)))
        plan = service.create_plan(project.id, PlanDraft(requirements="Independent arithmetic helpers", tasks=drafts))
        approved = service.approve_plan(project.id, plan.id, plan.version)
        service.start_run(project.id, RunRequest(plan_id=plan.id, expected_version=approved.version), "parallel")

        def scope():
            head = next(s for s in service.branches(project.id).snapshots if s.ref == target)
            return dict(snapshot_id=head.id, ref=target, commit_sha=head.commit_sha)

        def send(task_id, action, **fields):
            with db.read(project.id) as repos:
                version = repos.tasks.get(task_id).version
            return execute(db, project.id, task_id, HarnessCommand(
                **scope(), action=action, expected_version=version, harness="codex", **fields))

        def queue(action="inspect", expected=None):
            return manage(db, project.id, QueueCommand(
                **scope(), action=action, expected=expected, all_branches=False))

        def branch(task_id):
            reviewed = send(task_id, "review")
            output = send(task_id, "approve", attempt_id=reviewed.attempt_id, preview_hash=reviewed.preview_hash)
            self.assertEqual(output.task.stage, "optimize", output.verification)
            return reviewed.attempt_id

        def merge(task_id, candidate):
            return send(task_id, "merge", attempt_id=candidate.attempt_id,
                        candidate_id=candidate.candidate_id, candidate_sha=candidate.candidate_sha).task

        both = Barrier(2, timeout=30)
        native = repository.codex_json

        def work(schema, prompt, content, *, session):
            if not session.thread_id and content["task"] != "Document arithmetic" and not content["feedback"]:
                both.wait()
            if live:
                return native(schema, prompt, content, session=session)
            name = {"Multiply integers": "multiply", "Subtract integers": "subtract"}.get(content["task"])
            if not name:
                path, text = "docs/arithmetic.md", "Multiplication and subtraction"
            else:
                path = ("multiply" if conflict and not content["feedback"] else name) + ".js"
                text = "module.exports = (a, b) => " + ("a * b" if name == "multiply" else "a - b") + ";\n"
            if overlap:
                return schema(question="", reads=[], edits=[
                    repository.Edit(path=PATH, before=f"// {name} here", after=f"// {name} operation")])
            return schema(question="", reads=[], edits=[repository.Edit(path=path, before="", after=text)])

        self.enterContext(patch.object(repository, "codex_json", side_effect=work))
        if not live:
            self.enterContext(patch.object(repository, "local_docker"))
            self.enterContext(patch.object(repository, "_run_check", return_value={"exit_code": 0}))
        pool = WorkerPool(db)
        self.addCleanup(pool.close)
        queue("schedule", queue().revision)
        pool.tick()
        if len(pool.jobs) != 2:
            both.abort()
        self.assertEqual({key[1] for key in pool.jobs}, {a, b})
        for future in pool.jobs.values():
            future.result(timeout=180)
        with db.read(project.id) as repos:
            self.assertEqual({repos.tasks.get(key).execution_state for key in (a, b)}, {"paused"})
            self.assertEqual(repos.tasks.get(child).execution_state, "queued")
        first = branch(a)
        ca = send(a, "candidate", attempt_id=first)
        with self.assertRaisesRegex(Blocked, "other.*(review|proposal)"):
            merge(a, ca)
        self.assertEqual(self.git("rev-parse", target), initial)
        second = branch(b)
        cb = send(b, "candidate", attempt_id=second)
        self.assertEqual(cb.task.integration_state, "verified")
        self.assertEqual(merge(a, ca).stage, "done")
        pool.tick()
        self.assertFalse(pool.jobs)
        with self.assertRaises(Blocked):
            merge(b, cb)
        if not live:
            outside = self.git("commit-tree", initial + "^{tree}", "-p", ca.candidate_sha, "-m", "External change")
            self.git("update-ref", target, outside, ca.candidate_sha)
            with self.assertRaisesRegex(Blocked, "outside approved merges"):
                send(b, "candidate", attempt_id=second)
            self.git("update-ref", target, ca.candidate_sha, outside)
        updated = send(b, "candidate", attempt_id=second, repair_on_failure=conflict)
        if conflict or overlap:
            self.assertEqual(self.git("rev-parse", target), ca.candidate_sha)
            self.assertEqual(self.git("rev-parse", "HEAD"), initial)
            if overlap:
                self.assertEqual(updated.task.integration_state, "blocked")
                self.assertIn("reviewed proposal", updated.task.blocker)
                with self.assertRaises(Blocked):
                    send(b, "repair", attempt_id=first)
                updated = send(b, "repair", attempt_id=second)
            self.assertIn("repair", updated.repair_notice.lower())
            self.assertEqual((updated.task.stage, updated.task.execution_state), ("build", "ready"))
            with db.read(project.id) as repos:
                blocked = repos.merge_candidates.get(repos.local_candidates.latest(second).candidate_id)
                self.assertEqual(blocked.state, "blocked")
                self.assertIn("conflict" if conflict else "reviewed proposal", blocked.reason)
                self.assertEqual({q.task_id for q in repos.workers.queue()}, {b, child})
                self.assertEqual(repos.tasks.get(child).execution_state, "queued")
            pool.tick()
            repair, = pool.jobs.values()
            repair.result(timeout=45)
            repaired = branch(b)
            self.assertNotEqual(repaired, second)
            with db.read(project.id) as repos:
                self.assertEqual(repos.snapshots.get(repos.attempts.get(repaired).snapshot_id).commit_sha, ca.candidate_sha)
            self.assertEqual(merge(b, send(b, "candidate", attempt_id=repaired)).stage, "done")
            with db.read(project.id) as repos:
                self.assertEqual(repos.tasks.get(child).execution_state, "ready")
                self.assertEqual(len(repos.attempts.for_task(b)), 2)
            return
        self.assertNotEqual(cb.candidate_id, updated.candidate_id)
        self.assertNotEqual(cb.candidate_sha, updated.candidate_sha)
        self.assertIn("subtract.js", updated.patch)
        self.assertNotIn("multiply.js", updated.patch)
        with db.read(project.id) as repos:
            self.assertEqual(repos.merge_candidates.get(cb.candidate_id).state, "stale")
            record = repos.merge_candidates.get(updated.candidate_id)
            self.assertEqual(record.expected_target_sha, ca.candidate_sha)
            checked, = repos.verification.recent(repos.snapshots.get(record.candidate_snapshot_id))
            self.assertEqual((checked.state, checked.phase, checked.reused_from), ("passed", "candidate", None))
        with self.assertRaises(Blocked):
            merge(b, cb)
        self.assertEqual(merge(b, updated).stage, "done")
        for name in ("multiply.js", "subtract.js"):
            self.assertIn("exports", self.git("show", target + ":" + name))
        self.assertEqual(self.git("rev-parse", "HEAD"), initial)
        self.assertFalse(self.git("status", "--porcelain"))
        pool.tick()
        pending, = pool.jobs.values()
        pending.result(timeout=180)
        with db.read(project.id) as repos:
            attempt, = repos.attempts.for_task(child)
            self.assertEqual(attempt.state, "paused", repos.tasks.get(child).blocker)
            self.assertEqual(repos.snapshots.get(attempt.snapshot_id).commit_sha, updated.candidate_sha)
            self.assertFalse(repos.workers.queue())

    def test_board_managed_integration_requires_exact_approval(self):
        self.managed_integration()

    def test_requirement_change_after_verification_prevents_publication(self):
        self.managed_integration(stale=True)

    def managed_integration(self, *, stale=False):
        db = Database(self.root.parent / "managed.sqlite3")
        db.migrate()
        service = ProjectService(db)
        project = service.register(ProjectRegistration(
            repo_root=str(self.root), integration_ref=REF, goal="Math", managed_integration=True)).project
        target = project.integration_ref
        self.assertTrue(target.startswith("refs/heads/factory/integration/"))
        follow = uuid4()
        plan = service.create_plan(project.id, PlanDraft(requirements="Math", tasks=(
            TaskDraft(id=self.task, title="Fix addition", acceptance=("Add two numbers",), harness="codex"),
            TaskDraft(id=follow, title="Add documentation", acceptance=("Explain addition",),
                      dependency_ids=(self.task,), harness="codex"),
        )))
        approved = service.approve_plan(project.id, plan.id, plan.version)
        service.start_run(project.id, RunRequest(plan_id=plan.id, expected_version=approved.version), "auto")
        task, scope = operator.ready(db, project.id, self.task)

        def send(action, **kwargs):
            return execute(Database(db.path), project.id, task.id, HarnessCommand(
                **scope.model_dump(), expected_version=task.version, action=action, harness="codex", **kwargs))

        self.enterContext(patch.object(repository, "local_docker"))
        self.enterContext(patch.object(repository, "_run_check", return_value={"exit_code": 0}))
        edit = repository.Edit(path=PATH, before="a - b", after="a + b")
        with patch.object(repository, "codex_json", return_value=repository.Turn(reads=[], edits=[edit])):
            task = send("repository").task
        review = send("review")
        with patch("app.agents.release.verify", side_effect=Blocked("temporary")):
            task = send("approve", attempt_id=review.attempt_id, preview_hash=review.preview_hash).task
        self.assertEqual(task.stage, "test")
        task = send("verify", attempt_id=review.attempt_id).task
        with self.assertRaises(Blocked):
            send("candidate", attempt_id=uuid4())
        candidate = send("candidate", attempt_id=review.attempt_id)
        task = candidate.task
        self.assertEqual(task.integration_state, "verified")
        self.assertIn("a + b", candidate.patch)
        self.assertEqual(send("candidate", attempt_id=review.attempt_id).candidate_id, candidate.candidate_id)
        approval = dict(attempt_id=review.attempt_id, candidate_id=candidate.candidate_id,
                        candidate_sha=candidate.candidate_sha)
        for key, value in (("candidate_id", uuid4()), ("candidate_sha", self.scope.commit_sha)):
            with self.assertRaises(Blocked):
                send("merge", **{**approval, key: value})
        self.assertEqual(self.git("rev-parse", target), scope.commit_sha)
        if stale:
            from app.knowledge.decisions import FactService, Decision
            FactService(db).decide(project.id, Decision(**scope.model_dump(), topic="Return type",
                                   text="Return a decimal."))
            with self.assertRaisesRegex(Blocked, "requirements changed"):
                send("merge", **approval)
            self.assertEqual(self.git("rev-parse", target), scope.commit_sha)
            return
        with patch("app.agents.release._transition", side_effect=RuntimeError("simulated crash")):
            with self.assertRaises(RuntimeError):
                send("merge", **approval)
        with patch("app.workspace.merge.MergeQueue.publish", side_effect=AssertionError("no replay")):
            reconcile(Database(db.path))
            reconcile(Database(db.path))
        with db.read(project.id) as repos:
            task = repos.tasks.get(task.id)
        self.assertEqual(task.stage, "done")
        self.assertEqual(self.git("rev-parse", target), candidate.candidate_sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), scope.commit_sha)
        with self.assertRaises(ProjectError):
            send("merge", **approval)
        head = service.branches(project.id).snapshots[0]
        scope = scope.model_copy(update=dict(snapshot_id=head.id, commit_sha=head.commit_sha))
        self.assertEqual(send("output").commit, candidate.commit)
        task, initial = operator.ready(db, project.id, follow)
        self.assertNotEqual(initial.commit_sha, scope.commit_sha)
        self.git("update-ref", target, initial.commit_sha, head.commit_sha)
        with self.assertRaisesRegex(Blocked, "moved back"):
            repository.start(db, task, initial, None)
        self.git("update-ref", target, head.commit_sha, initial.commit_sha)
        edit = repository.Edit(path="docs/math.md", before="", after="Addition returns the sum.")
        with patch.object(repository, "codex_json", return_value=repository.Turn(reads=[], edits=[edit])):
            task = send("repository").task
        self.assertEqual(task.execution_state, "paused", task.blocker)
        with db.read(project.id) as repos:
            self.assertEqual(repos.attempts.for_task(follow)[0].snapshot_id, head.id)
        proposal = send("review")
        task = send("reject", attempt_id=proposal.attempt_id, preview_hash=proposal.preview_hash).task
        task = Scheduler(db).retry(project.id, follow, expected_version=task.version)
        self.git("commit", "--allow-empty", "-m", "Independent change")
        self.git("update-ref", target, "HEAD", head.commit_sha)
        changed = service.branches(project.id).snapshots[0]
        scope = scope.model_copy(update=dict(snapshot_id=changed.id, commit_sha=changed.commit_sha))
        with self.assertRaisesRegex(Blocked, "outside approved merges"):
            send("repository")

    def test_confirmed_block_terminator_needs_only_one_turn(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        original = "function save(){clear();notify('saved')}"
        reply = repository.Turn(reads=[], edits=[repository.Edit(
            path=PATH, before="clear();notify('saved');", after="reset();notify('done');")])
        with patch.object(repository, "inventory", return_value=({PATH}, {PATH: original})), \
                patch.object(repository, "codex_json", return_value=reply) as model, \
                patch.object(repository, "project_suite", return_value=(
                    ["npm test"], [{"exit_code": 0, "step": "npm test"}])) as suite:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        model.assert_called_once()
        suite.assert_called_once()
        self.assertEqual(suite.call_args.args[2][PATH], "function save(){reset();notify('done')}")
        self.assertIn("All eligible source is included", model.call_args.args[2]["source_limit"])
        self.assertIsNone(model.call_args.kwargs["session"].read_source)

    def test_rejected_batch_keeps_source_and_sends_only_exact_diagnostic(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        def turn(old):
            return repository.Turn(reads=[], edits=[
                repository.Edit(path="new-function.js", before="", after="exports.value = 1;"),
                repository.Edit(path=PATH, before=old, after="return a + b;")])
        with patch.object(repository, "codex_json", side_effect=[
                turn("return a - b}"), turn("return a - b;")]) as model, \
                patch.object(repository, "project_suite", return_value=(
                    ["npm test"], [{"exit_code": 0, "step": "npm test"}])) as suite:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        suite.assert_called_once()
        retry = model.call_args_list[1].args[-1]
        self.assertEqual(retry["files"], {})
        self.assertIn("Edit 2 in math.js: before matched 0", retry["feedback"])
        self.assertIn("return a - b;", retry["feedback"])
        self.assertIn("No changes applied", retry["feedback"])
        shown, _ = repository.retrieval.excerpts({"x": "old", "y": "new"}, ["x", "y"],
                                                  {"x": "old", "y": "old"}, {}, "")
        self.assertEqual(shown, {"y": "new"})

    @unittest.skipUnless(os.getenv("GRAPHSYNC_PREVIEW_SMOKE") == "1", "Requires local Docker and Chromium")
    def test_static_task_records_actual_tests_and_paired_frames(self):
        (self.root / "index.html").write_text("<!doctype html><h1>Before</h1>")
        self.git("add", "index.html")
        self.git("commit", "-m", "Initial web page")
        task_id = uuid4()
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math UI", tasks=(TaskDraft(
            id=task_id, title="Correct the sum and heading", acceptance=("Display the result",),
            harness="codex", planned_paths=(PATH, "index.html")),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "ui")
        task, scope = operator.ready(self.db, self.project, task_id)
        self.assertEqual(scope.commit_sha, self.git("rev-parse", "HEAD"))
        reply = repository.Turn(reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="a + b"),
            repository.Edit(path="index.html", before="Before", after="After")])
        with patch.object(repository, "codex_json", return_value=reply) as model:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        model.assert_called_once()
        with self.db.read(self.project) as repos:
            run, = repos.verification.recent(repos.snapshots.get(scope.snapshot_id))
            self.assertEqual((run.phase, run.state, run.baseline_sha), ("proposal", "passed", scope.commit_sha))
            self.assertEqual([(s.kind, s.exit_code) for s in run.steps], [("test", 0), ("preview", 0)])
            self.assertIn(b"pass", repos.verification.artifact(run, run.steps[0].artifact_id)[1])
            self.assertEqual(len(run.frames), 3)
            for a, b in zip(run.baseline_frames, run.frames, strict=True):
                self.assertEqual((a.device, a.width, a.height), (b.device, b.width, b.height))
                self.assertNotEqual(repos.verification.artifact(run, a.id)[2],
                                    repos.verification.artifact(run, b.id)[2])
            with self.assertRaises(repository.SetupBlocked):
                repository.require_frames(run.frames[:-1])
            with self.assertRaises(repository.SetupBlocked):
                repository.require_frames([f.model_copy(update={"page_errors": 1}) for f in run.frames])

    def test_identical_rejection_stops_before_another_paid_turn(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        reply = repository.Turn(reads=[], edits=[
            repository.Edit(path=PATH, before="return a - b}", after="return a + b;")])
        with patch.object(repository, "codex_json", return_value=reply) as model, \
                patch.object(repository, "project_suite") as suite:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "failed")
        self.assertIn("Repeated rejected edit", result.blocker)
        self.assertEqual(model.call_count, 2)
        suite.assert_not_called()

    def test_identical_restricted_batch_stops_without_echoing_secrets(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, task.id)
        reply = repository.Turn(reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="password=hidden-value")])
        with patch.object(repository, "codex_json", return_value=reply) as model, patch.object(
                repository, "project_suite") as suite:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "failed")
        self.assertIn("Repeated rejected edit", result.blocker)
        self.assertNotIn("hidden-value", str(model.call_args.args))
        self.assertEqual(model.call_count, 2)
        suite.assert_not_called()

    def test_empty_repository_disables_source_tool(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        def create(schema, prompt, context, *, session):
            self.assertIsNone(session.read_source)
            self.assertIn("Empty repository", context["source_limit"])
            self.assertFalse(context["inventory"])
            return repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before="", after=SOURCE)])
        with patch.object(repository, "inventory", return_value=(set(), {})), \
                patch.object(repository, "codex_json", side_effect=create) as model, \
                patch.object(repository, "project_suite", return_value=(
                    ["npm test"], [{"exit_code": 0, "step": "npm test"}])):
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        model.assert_called_once()

    def test_failed_check_only_refreshes_the_implicated_changed_file(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        first = repository.Turn(reads=[], edits=[
            repository.Edit(path=PATH, before="a - b", after="a * b"),
            repository.Edit(path="notes.md", before="", after="A brief explanation")])
        second = repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before="a * b", after="a + b")])
        with patch.object(repository, "codex_json", side_effect=[first, second]) as model, \
                patch.object(repository, "project_suite", side_effect=[
                    repository.CheckFailed("Node", 1, "wrong result at math.js:1"),
                    (["npm test"], [{"exit_code": 0, "step": "npm test"}])]):
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        self.assertEqual(set(model.call_args.args[2]["files"]), {PATH})
        self.assertIn("a * b", model.call_args.args[2]["files"][PATH])

    def test_followup_resumes_checked_candidate_on_one_ticket(self):
        self._followup(False)

    def test_failed_branch_check_resumes_original_thread(self):
        self._followup(True)

    def _followup(self, branch):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, task.id)
        thread, first_turn = str(uuid4()), str(uuid4())
        seen = []

        def send(action, version, **fields):
            return execute(self.db, self.project, task.id, HarnessCommand(**scope.model_dump(),
                expected_version=version, action=action, harness="codex", **fields))

        def submit(schema, prompt, context, *, session):
            seen.append((context, session.resume))
            session.model, session.identity = "coding", "account"
            session.thread_id = session.resume["thread"] if session.resume else thread
            session.turn_id = first_turn if len(seen) == 1 else str(uuid4())
            session.persist(True)
            before, after = ("a - b", "a * b") if len(seen) == 1 else ("a * b", "a + b")
            return repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before=before, after=after)])

        pool = WorkerPool(self.db)
        self.addCleanup(pool.close)
        checks = [{"exit_code": 0}]
        if branch:
            checks.append({"exit_code": 1, "stdout": "expected sum", "stderr": "password=do-not-share"})
        checks.append({"exit_code": 0})
        with patch.object(repository, "codex_json", side_effect=submit), patch.object(
                repository, "local_docker"), patch.object(repository, "_run_check", side_effect=checks):
            result = repository.start(self.db, task, scope, None)
            self.assertEqual(result.execution_state, "paused", result.blocker)
            review = send("review", result.version)
            self.assertIsNotNone(review.repair_until)
            with self.db.read(self.project) as repos:
                self.assertFalse(repos.workers.has_work())
                self.assertIsNone(repos.workers.load(review.attempt_id))
                self.assertNotIn("changes", repos.workers.load(review.attempt_id, review=True))
            ref = dict(attempt_id=review.attempt_id, preview_hash=review.preview_hash)
            if branch:
                queued = send("approve", result.version, repair_on_failure=True, **ref)
            else:
                with patch("app.agents.repairs.time", return_value=review.repair_until + 1), self.assertRaises(Blocked):
                    send("repair", result.version, repair_feedback="expected sum", **ref)
                for note, preview in [("password=do-not-share", review.preview_hash), ("expected sum", "wrong")]:
                    with self.assertRaises(Blocked):
                        send("repair", result.version, repair_feedback=note, preview_hash=preview,
                             attempt_id=review.attempt_id)
                queued = send("repair", result.version, repair_feedback="expected sum", **ref)
            self.assertEqual(queued.task.execution_state, "ready", queued.repair_notice)
            with self.assertRaises(Blocked):
                send("repair", queued.task.version, repair_feedback="expected sum", **ref)
            pool.tick()
            job, = pool.jobs.values()
            job.result(timeout=30)
        with self.db.read(self.project) as repos:
            current = repos.tasks.get(task.id)
            self.assertEqual(current.execution_state, "paused", current.blocker)
            latest = repos.attempts.latest(task.id)
            self.assertNotEqual(latest.id, review.attempt_id)
            self.assertEqual(latest.session_id, thread)
            self.assertNotEqual(repos.grants.for_attempt(latest.id)[0].id,
                                repos.grants.for_attempt(review.attempt_id)[0].id)
            self.assertFalse(repos.workers.has_work())
            self.assertIn("a + b", repos.local_proposals.get(latest.id).replacement)
        self.assertEqual(len(seen), 2)
        context, resume = seen[1]
        self.assertEqual(resume["turn_id"], first_turn)
        self.assertFalse(resume["pending"])
        self.assertTrue(context["continuation"])
        self.assertFalse(context["files"])
        self.assertEqual(context["knowledge"]["changed"], [])
        self.assertEqual(context["knowledge"]["removed"], [])
        self.assertNotIn("acceptance", context)
        self.assertIn("expected sum", context["feedback"])
        self.assertNotIn("do-not-share", str(context))

    def test_thread_repairs_authored_candidate_without_source_replay(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, task.id)
        attempts = []
        added = "new.test.js"

        def submit(schema, prompt, context, *, session):
            attempts.append(context)
            session.thread_id = session.thread_id or str(uuid4())
            session.turn_id = str(uuid4())
            session.persist(True)
            if len(attempts) == 1:
                edits = [repository.Edit(path=PATH, before="a - b", after="a * b"),
                         repository.Edit(path=added, before="", after="assert.equal(add(1,2),2)")]
            else:
                edits = [repository.Edit(path=PATH, before="a * b", after="a + b"),
                         repository.Edit(path=added, before="2),2)", after="2),3)")]
            return repository.Turn(reads=[], edits=edits)

        fail = repository.CheckFailed("npm test", 1, "expected 3 got 2\npassword=do-not-share")
        with patch.object(repository, "codex_json", side_effect=submit), \
                patch.object(repository, "project_suite", side_effect=[
                    fail, (["npm test"], [{"exit_code": 0, "step": "npm test"}])]) as suite:
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[1]["files"], {})
        self.assertIn("expected 3", attempts[1]["feedback"])
        self.assertNotIn("do-not-share", attempts[1]["feedback"])
        self.assertEqual(suite.call_args.args[2][added], "assert.equal(add(1,2),3)")
        self.assertIn("a + b", suite.call_args.args[2][PATH])

    def test_repository_repair_uses_last_candidate_and_redacted_failure(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        _, scope = operator.ready(self.db, self.project, self.task)
        def turn(before, after):
            return repository.Turn(reads=[], edits=[repository.Edit(path=PATH, before=before, after=after)])
        fail = repository.CheckFailed("npm test", 1, "expected 8 got 15\npassword=do-not-share")
        with patch.object(repository, "codex_json", side_effect=[
                turn("a - b", "a * b"), turn("a * b", "a / b"), turn("a / b", "a + b")]) as model, \
                patch.object(repository, "project_suite", side_effect=[
                    fail, fail, (["npm test"], [{"exit_code": 0, "step": "npm test"}])]):
            result = repository.start(self.db, task, scope, None)
        self.assertEqual(result.execution_state, "paused", result.blocker)
        self.assertEqual(model.call_count, 3)
        retry = model.call_args_list[1].args[-1]
        self.assertIn("a * b", retry["files"][PATH])
        self.assertIn("expected 8", retry["feedback"])
        self.assertNotIn("do-not-share", retry["feedback"])
        review = execute(self.db, self.project, self.task, HarnessCommand(**scope.model_dump(),
                         expected_version=result.version, action="review", harness="codex"))
        self.assertEqual(review.repairs, 2)
        from app.knowledge.decisions import FactService
        checks = [f for f in FactService(self.db).get(self.project, scope).facts if f.layer == "operational"]
        self.assertEqual([f.predicate for f in checks],
                         ["check.passed", "check.failed", "check.failed"])
        self.assertEqual({f.status for f in checks}, {"observed"})
        self.assertIn("npm test", checks[0].text)
        self.assertNotIn("do-not-share", str(checks))
        self.assertEqual([d.phase for d in review.routing], ["work", "repair", "repair"])
        self.assertTrue(all(d.mode == "fallback" for d in review.routing))
        self.assertIn("a + b", review.patch)
        self.assertEqual(review.commands, ("npm test",))
        request = Conversation(**scope.model_dump(), selected=self.task,
                               messages=({"role": "user", "text": "Which checks passed?"},))
        reply = Reply(message="npm test", action="none", task_id="", title="", acceptance=[])
        with patch("app.agents.chat.codex_json", return_value=reply) as client:
            chat(self.db, self.project, request)
        context = client.call_args.args[2]["selected_run"]
        self.assertEqual(context["repairs"], 2)
        self.assertEqual(context["commands"], ("npm test",))
        self.assertNotIn("patch", context)
        self.assertEqual(self.git("rev-parse", "HEAD"), scope.commit_sha)

    def test_startup_recovery_leaves_live_worker_and_fails_abandoned_attempt(self):
        task = self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        scheduler = Scheduler(self.db)
        reserved, attempt = scheduler.reserve_attempt(self.project, task.id, self.scope.id,
            expected_version=task.version, provider=repository.PROVIDER)
        running = scheduler.record_attempt(self.project, task.id, attempt.id, "running",
                                           expected_version=reserved.version)
        with _exclusive(self.db, task.id):
            reconcile(Database(self.db.path))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(task.id), running)
        reconcile(Database(self.db.path))
        reconcile(Database(self.db.path))
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(task.id).execution_state, "failed")
            self.assertEqual(repos.attempts.get(attempt.id).state, "failed")

    def test_running_stop_is_scoped_and_confirmed_after_exit(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.agents.control import checkpoint
        from app.agents.session import _Server
        from queue import Queue
        from time import monotonic

        self.select_harness(Job(self.task, PATH, "add", TEST), "codex")
        initial, scope = operator.ready(self.db, self.project, self.task)
        entered, cleanup, release = Event(), Event(), Event()
        server = object.__new__(_Server)
        server.messages = Queue()

        def wait_on_codex(*args):
            entered.set()
            try:
                server.receive(monotonic() + 8)
            finally:
                cleanup.set()
                release.wait(5)
            checkpoint()

        def send(action, version):
            return execute(self.db, self.project, self.task, HarnessCommand(
                **scope.model_dump(), expected_version=version, action=action, harness="codex"))

        with patch.object(repository, "generate", side_effect=wait_on_codex), ThreadPoolExecutor(1) as pool:
            worker = pool.submit(repository.start, self.db, initial, scope, None)
            self.assertTrue(entered.wait(8))
            with self.db.read(self.project) as repos:
                running = repos.tasks.get(self.task)
            with self.assertRaises(Blocked):
                send("stop", initial.version)
            with self.assertRaises(Blocked):
                send("recover", running.version)
            self.assertEqual(send("output", running.version).worker, "active")
            self.assertEqual(send("stop", running.version).worker, "stopping")
            self.assertTrue(cleanup.wait(2))
            self.assertEqual(send("output", running.version).task.execution_state, "running")
            release.set()
            task = worker.result(timeout=5)
        self.assertEqual(task.execution_state, "canceled")
        with self.db.read(self.project) as repos:
            attempt, = repos.attempts.for_task(self.task)
            self.assertEqual(attempt.state, "canceled")
            self.assertIsNone(repos.local_proposals.get(attempt.id))
        self.assertEqual(self.git("rev-parse", "HEAD"), scope.commit_sha)

    def test_repository_denies_hidden_and_escaping_paths(self):
        for path in ("../secret.js", ".git/config", ".env", "skills/internal/SKILL.md", "src/credentials.json",
                     "lib/config.py", "LIB", "out/link.js", "link.js/nested.js"):
            with self.assertRaises(Blocked, msg=path):
                repository.apply_edits({}, {"lib/config.py", "out/link.js", "link.js"}, {},
                                       [repository.Edit(path=path, before="", after="text")])

    def test_branch_question_reports_decisions_conflicts_failures_and_cited_static_hints(self):
        from app.knowledge.decisions import Decision, FactService
        _, scope = operator.ready(self.db, self.project, self.task)
        def ask(query, layer="auto"):
            return chat(self.db, self.project, Conversation(**scope.model_dump(), repository=True, layer=layer,
                        messages=({"role": "user", "text": query},)))
        facts = FactService(self.db)
        approved = facts.decide(self.project, Decision(**scope.model_dump(), topic="Decimals",
                                text="Use fixed precision."))
        decision = next(f for f in approved.facts if f.predicate == "intent.decision")
        with patch("app.agents.questions.codex_json", side_effect=AssertionError("no model needed")):
            result = ask("What did we decide about decimals?")
            self.assertIn("Use fixed precision.", result.message)
            self.assertEqual(result.findings[0].evidence_id, decision.evidence_id)
            self.assertEqual(result.action, "none")
            self.assertTrue(ask("What did we decide about mushrooms?").insufficient)
            self.assertTrue(ask("Which checks failed?").insufficient)
            both = ask("How does add work?", "semantic")
            self.assertTrue({PATH, "extra.js"} <= {item.path for item in both.findings})
            inference = ask("How does add work in math.js?", "semantic")
            self.assertTrue(inference.findings)
            self.assertEqual(inference.findings[0].status, "inferred")
            self.assertEqual(inference.findings[0].path, PATH)
            self.assertIn("a - b", inference.findings[0].text)
            self.assertFalse(inference.insufficient)
            facts.decide(self.project, Decision(**scope.model_dump(), topic="Decimals",
                         text="Use floating point.", visibility="project"))
            disputed = ask("What is the decision on decimals?")
            self.assertIn("disagree", disputed.message)
            self.assertEqual({f.status for f in disputed.findings}, {"disputed"})
            self.assertEqual(len(disputed.findings), 2)

    def test_repository_question_uses_exact_branch_sources_or_abstains(self):
        _, scope = operator.ready(self.db, self.project, self.task)
        def ask(query):
            return chat(self.db, self.project, Conversation(**scope.model_dump(), repository=True,
                        messages=({"role": "user", "text": query},)))
        (self.root / PATH).write_text("private uncommitted information")
        with patch("app.agents.questions.codex_json", return_value=Answer(answer="It subtracts.", references=[1])) as client:
            result = ask("How does add in math.js work?")
            self.assertEqual(result.action, "none")
            self.assertEqual(result.message, "It subtracts.")
            self.assertEqual(result.sources[0].path, PATH)
            self.assertEqual(result.sources[0].commit, scope.commit_sha)
            self.assertIn("a - b", result.sources[0].excerpt)
            self.assertNotIn("uncommitted", str(client.call_args))
            client.return_value = Answer(answer="Unsupported claim", references=[99])
            self.assertEqual(ask("How does add work?").message, UNKNOWN)
            client.reset_mock()
            self.assertEqual(ask("NonexistentQuasarField").message, UNKNOWN)
            client.assert_not_called()
        self.git("commit", "-am", "Moved")
        with self.assertRaises(ProjectError):
            ask("How does add work?")

    def test_chat_is_advisory_and_branch_bound(self):
        task, scope = operator.ready(self.db, self.project, self.task)
        request = Conversation(**scope.model_dump(), messages=({"role":"user", "text":"Pause this task"},),
                               selected=self.task)
        reply = Reply(message="Please confirm.", action="pause", task_id=str(self.task), title="", acceptance=[])
        with patch("app.agents.chat.codex_json", return_value=reply):
            response = chat(self.db, self.project, request)
            self.assertEqual(response.version, task.version)
            self.assertEqual(response.action, "pause")
            with self.assertRaises(Blocked):
                chat(self.db, self.project, request.model_copy(update={"selected": uuid4()}))
        self.assertEqual(operator.ready(self.db, self.project, self.task)[0], task)

    def test_feature_dispatch_uses_run_branch_pin(self):
        self.git("switch", "-c", "feature")
        (self.root / PATH).write_text(SOURCE.replace("a - b", "a * b"))
        self.git("commit", "-am", "Different definition")
        self.git("switch", "main")
        job = Job(uuid4(), PATH, "add", TEST)
        plan = self.service.create_plan(self.project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=job.task, title="Fix addition", acceptance=("Sum a and b",),
            target_ref="refs/heads/feature", planned_paths=(PATH, TEST)),)))
        approved = self.service.approve_plan(self.project, plan.id, plan.version)
        self.service.start_run(self.project, RunRequest(plan_id=plan.id, expected_version=approved.version), "feature")
        self.select_harness(job, "codex")
        self.offline()
        adapter = Mock(return_value=Replacement(replacement="function add(a,b){return a+b;}"))
        with patch.dict(operator.ADAPTERS, codex=adapter):
            result = dispatch(self.db, self.project, [job], "ministral-3:3b")[0]
        self.assertEqual(result.get("harness"), "codex", result)
        self.assertIn("a * b", adapter.call_args.args[-1])
        self.generate.assert_not_called()

    def test_selected_adapter_and_active_lock(self):
        job = Job(self.task, PATH, "add", TEST)
        task = self.select_harness(job, "opencode")
        self.assertEqual(task.harness, "opencode")
        self.assertEqual(Scheduler(Database(self.db.path)).ready(self.project)[0].harness, "opencode")
        self.offline()
        adapter = Mock(return_value=Replacement(replacement="function add(a,b){return a+b;}"))
        with patch.dict(operator.ADAPTERS, opencode=adapter):
            result = dispatch(self.db, self.project, [job], "ministral-3:3b")[0]
        adapter.assert_called_once()
        self.generate.assert_not_called()
        self.assertEqual(result.get("harness"), "opencode", result)
        with self.db.read(self.project) as repos:
            current = repos.tasks.get(self.task)
        with self.assertRaises(SchedulerError):
            Scheduler(self.db).control(self.project, self.task, "set_harness", harness="codex",
                                       expected_version=current.version)

    def test_unavailable_harness_does_not_fall_back(self):
        job = Job(self.task, PATH, "add", TEST)
        self.select_harness(job, "codex")
        self.offline()
        with patch.dict(operator.ADAPTERS, codex=Mock(side_effect=Blocked("Harness unavailable"))):
            result = dispatch(self.db, self.project, [job], "ministral-3:3b", repair=True)[0]
        with self.db.read(self.project) as repos:
            self.assertEqual(repos.tasks.get(job.task).blocker, "Harness unavailable")
        self.assertIn("error", result)
        self.generate.assert_not_called()
        self.assertEqual([entry["state"] for entry in history(self.db, self.project)], ["failed"])

    def test_durable_concurrent_dispatch_and_review(self):
        self.offline()
        barrier = Barrier(2)

        def check_pair(name, source, test_name, test):
            barrier.wait(timeout=30)
            return {"source_sha256": sha256(source).hexdigest(), "exit_code": 0}

        jobs = self.jobs()
        with patch.object(operator, "check", side_effect=check_pair):
            results = dispatch(self.db, self.project, jobs, "ministral-3:3b")
        self.assertTrue(all(r.get("state") == "paused" for r in results), results)
        db = Database(self.db.path)
        self.assertEqual(len(list(history(db, self.project))), 2)
        self.assertFalse(Scheduler(db).ready(self.project))
        self.assertIn("error", dispatch(db, self.project, jobs[:1], "ministral-3:3b")[0])
        first, second = [UUID(item["attempt"]) for item in results]
        with self.assertRaises(Blocked):
            apply_proposal(db, uuid4(), first, lambda _: True)
        self.assertIsNone(apply_proposal(db, self.project, first, lambda _: False))
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)
        a, b = [apply_proposal(db, self.project, job, lambda _: True) for job in (first, second)]
        self.assertNotEqual(a.branch_ref, b.branch_ref)
        self.assertEqual(self.git("diff", "--name-only", "HEAD", a.commit_sha), PATH)
        self.assertEqual(self.git("diff", "--name-only", "HEAD", b.commit_sha), "extra.js")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        with db.read(self.project) as repos:
            task = repos.tasks.get(self.task)
            self.assertEqual((task.stage, task.execution_state, task.integration_state), ("test", "ready", "pending"))
        with self.assertRaises(Blocked):
            apply_proposal(db, self.project, first, lambda _: True)

    def test_recover_requires_stopped_dispatcher(self):
        scheduler = Scheduler(self.db)
        task = scheduler.ready(self.project)[0]
        _, attempt = scheduler.reserve_attempt(self.project, self.task, self.scope.id,
                                               expected_version=task.version, provider="ollama-local-review")
        with _exclusive(self.db, self.task), self.assertRaises(Blocked):
            recover(self.db, self.project, attempt.id)
        failed = recover(self.db, self.project, attempt.id)
        self.assertEqual(failed.execution_state, "failed")
        self.assertEqual(scheduler.retry(self.project, self.task, expected_version=failed.version).execution_state, "ready")

    def test_bounded_repair_and_rejection(self):
        self.offline()
        job = Job(self.task, PATH, "add", TEST)
        with patch.object(operator, "check", side_effect=[{"exit_code": 1}, {"exit_code": 0}]):
            result = dispatch(self.db, self.project, [job], "ministral-3:3b", repair=True)[0]
        self.assertEqual(result.get("state"), "paused", result)
        self.assertEqual(self.generate.call_count, 2)
        self.assertIn("prior candidate", self.generate.call_args.args[2][-1])
        self.assertEqual(recover(self.db, self.project, UUID(result["attempt"]), reject=True).execution_state, "failed")
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)

    def managed(self):
        target = "refs/heads/factory/integration/product"
        self.git("branch", target.removeprefix("refs/heads/"))
        db = Database(self.db.path.with_name("managed.sqlite3"))
        db.migrate()
        service = ProjectService(db)
        project = service.register(ProjectRegistration(repo_root=str(self.root), integration_ref=target,
                                                        goal="Release math")).project.id
        task = uuid4()
        plan = service.create_plan(project, PlanDraft(requirements="Math", tasks=(TaskDraft(
            id=task, title="Fix addition", acceptance=("Return the sum of a and b",),
            harness="ollama", planned_paths=(PATH, TEST)),)))
        approved = service.approve_plan(project, plan.id, plan.version)
        service.start_run(project, RunRequest(plan_id=plan.id, expected_version=approved.version), "managed")
        result = dispatch(db, project, [Job(task, PATH, "add", TEST)], "ministral-3:3b")[0]
        self.assertEqual(result.get("state"), "paused", result)
        attempt = UUID(result["attempt"])
        apply_proposal(db, project, attempt, lambda _: True)
        return db, project, task, attempt, target

    def mock_checks(self):
        self.offline()
        self.enterContext(patch.object(operator, "check", side_effect=lambda name, source, *args: {
            "source_sha256": sha256(source).hexdigest(), "exit_code": 0}))
        return self.enterContext(patch("app.agents.release.check_suite", return_value={"exit_code": 0}))

    def test_unsupported_suite_does_not_launch_docker(self):
        with patch("app.agents.local.run") as runner:
            with self.assertRaises(Blocked):
                check_suite({"nested/math.js": SOURCE, TEST: CHECK}, [TEST])
            with self.assertRaises(Blocked):
                check_suite({"other.py": "x=1", TEST: CHECK}, [TEST])
            with self.assertRaises(Blocked):
                check("test_subject.py", b"x=1", "test_other.py", "pass")
            runner.assert_not_called()

    def test_target_move_after_approval_is_blocked(self):
        self.mock_checks()
        db, project, task, attempt, target = self.managed()
        verify(db, project, attempt)
        candidate = candidate_for(db, project, attempt)

        def move(_):
            self.git("commit", "--allow-empty", "-m", "Independent change")
            self.git("update-ref", target, "HEAD", self.scope.commit_sha)
            return True

        result = publish(db, project, candidate.id, target, move)
        self.assertEqual(result.state, "stale")
        self.assertEqual(self.git("rev-parse", target), self.git("rev-parse", "HEAD"))
        with db.read(project) as repos:
            self.assertEqual(repos.tasks.get(task).integration_state, "blocked")
        replacement = candidate_for(db, project, attempt)
        self.assertNotEqual(replacement.id, candidate.id)
        self.assertEqual(replacement.state, "verified")

    def test_cannot_verify_base_or_replay_superseded_candidate(self):
        self.mock_checks()
        db, project, task, attempt, target = self.managed()
        with db.read(project) as repos:
            base = repos.attempts.get(attempt).snapshot_id
            version = repos.tasks.get(task).version
        report = VerificationResult(snapshot_id=base, checks=(CommandResult(state="exited", exit_code=0),))
        with self.assertRaises(SchedulerError):
            Scheduler(db).record_verification(project, task, report, expected_version=version)
        verify(db, project, attempt)
        with patch("app.agents.release.check_suite", return_value={"exit_code": 1, "stdout": "", "stderr": ""}):
            first = candidate_for(db, project, attempt)
        self.assertEqual(first.state, "blocked")
        replacement = candidate_for(db, project, attempt)
        self.assertEqual(candidate_for(Database(db.path), project, attempt).id, replacement.id)
        with self.assertRaises(Blocked):
            publish(db, project, first.id, target, lambda _: self.fail("Obsolete candidate"))
        self.assertEqual(self.git("rev-parse", target), self.scope.commit_sha)

    def test_merge_inventory_reports_real_conflicts_and_stale_approvals(self):
        from app.projects.overview import OverviewRequest, overview
        self.mock_checks()
        db, project, task, attempt, target = self.managed()
        verify(db, project, attempt)
        candidate = candidate_for(db, project, attempt)

        def read_view():
            tip = ProjectService(db).branches(project).snapshots[0]
            return overview(db, project, OverviewRequest(snapshot_id=tip.id, ref=tip.ref, commit_sha=tip.commit_sha))

        view = read_view()
        self.assertEqual(len(view.queue), 1)
        entry = view.queue[0]
        self.assertEqual(entry.task_id, task)
        self.assertEqual(entry.title, "Fix addition")
        self.assertEqual(entry.candidate_sha, candidate.candidate_sha)
        self.assertEqual(entry.state, "verified")
        self.assertEqual(entry.exit_codes, (0,))
        self.assertTrue(entry.current)
        self.assertFalse(entry.approved)
        output = next(row for row in view.branches if row.snapshot.ref == entry.source_ref)
        self.assertEqual(output.task_id, task)
        self.assertEqual(output.base_sha, self.scope.commit_sha)
        (self.root / PATH).write_text(SOURCE.replace("a - b", "a * b"))
        self.git("commit", "-am", "Concurrent edit")
        self.git("update-ref", target, "HEAD")
        self.assertFalse(read_view().queue[0].current)
        self.assertEqual(publish(db, project, candidate.id, target, lambda _: True).state, "stale")
        conflict = candidate_for(db, project, attempt)
        self.assertEqual(conflict.state, "blocked")
        view = read_view()
        self.assertEqual(view.queue[0].state, "blocked")
        self.assertIn("conflict", view.queue[0].reason)
        self.assertTrue(view.queue[0].current)
        self.assertFalse(view.queue[-1].current)
        self.assertEqual(self.git("rev-parse", target), self.git("rev-parse", "HEAD"))

    def test_verified_release(self):
        checks = self.mock_checks()
        db, project, task, attempt, target = self.managed()
        self.assertEqual(verify(db, project, attempt).stage, "optimize")
        candidate = candidate_for(db, project, attempt)
        self.assertEqual(candidate.state, "verified")
        self.assertEqual(checks.call_count, 2)
        self.assertEqual(len(checks.call_args.args[1]), 2)
        with self.assertRaises(Blocked):
            publish(db, project, candidate.id, REF, lambda _: True)
        self.assertEqual(publish(db, project, candidate.id, target, lambda _: False).state, "verified")
        self.assertEqual(self.git("rev-parse", target), self.scope.commit_sha)
        result = publish(Database(db.path), project, candidate.id, target, lambda _: True)
        self.assertEqual(result.state, "published")
        self.assertEqual(self.git("rev-parse", target), result.candidate_sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        with db.read(project) as repos:
            self.assertEqual(repos.tasks.get(task).stage, "done")

        from app.knowledge.facts import FactsService, FactScope
        current = FactScope(ref=target, commit_sha=result.candidate_sha)
        published = FactsService(db).view(project, current)
        self.assertTrue(published.facts and published.units)
        self.assertTrue(all(unit.commit_sha == result.candidate_sha for unit in published.units))

    def test_full_check_failure_blocks_candidate(self):
        checks = self.mock_checks()
        checks.return_value = {"exit_code": 1, "stdout": "", "stderr": "failure"}
        db, project, task, attempt, target = self.managed()
        result = verify(db, project, attempt)
        self.assertEqual((result.stage, result.execution_state), ("build", "failed"))
        with self.assertRaises(Blocked):
            candidate_for(db, project, attempt)
        self.assertEqual(self.git("rev-parse", target), self.scope.commit_sha)

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live_release(self):
        db, project, task, attempt, target = self.managed()
        self.assertEqual(verify(db, project, attempt).stage, "optimize")
        candidate = candidate_for(db, project, attempt)
        self.assertEqual(candidate.state, "verified")
        self.assertEqual(publish(db, project, candidate.id, target, lambda _: True).state, "published")
        self.assertEqual(self.git("rev-parse", target), candidate.candidate_sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)

    def test_review_and_publish_preserve_dirty_checkout(self):
        self.offline()
        (self.root / PATH).write_text("dirty")
        self.assertIsNone(self.review(lambda _: False))
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)
        result = self.review()
        self.assertIn("return a+b", self.git("show", result.commit_sha + ":" + PATH))
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        self.assertEqual((self.root / PATH).read_text(), "dirty")

    def test_unplanned_and_stale_rejected_before_model(self):
        self.offline()
        with self.assertRaises(Blocked):
            self.review(path="other.js")
        self.git("commit", "--allow-empty", "-m", "Moved")
        with self.assertRaises(ProjectError):
            self.review()
        self.generate.assert_not_called()

    def test_failure_blocks_approval(self):
        self.offline(1)
        with self.assertRaisesRegex(Blocked, "check failed"):
            self.review(lambda _: self.fail("Should not offer approval"))
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)

        summary = json.loads(self.output.getvalue().splitlines()[0])
        with Database(self.db.path).read(self.project) as repos:
            evidence = repos.evidence.get(UUID(summary["evidence_id"]))
            self.assertEqual(evidence.snapshot_id, self.scope.id)
            self.assertEqual(evidence.kind, "log")

    def test_pause_during_review(self):
        self.offline()

        def pause(_):
            task, scope = operator.ready(self.db, self.project, self.task)
            self.service.task_action(self.project, self.task, TaskAction(
                **scope.model_dump(), action="pause", expected_version=task.version))
            return True

        with self.assertRaises(Blocked):
            self.review(pause)
        self.assertEqual(self.git("branch", "--format=%(refname)"), REF)

    def test_sensitive_and_remote_inputs(self):
        with self.assertRaises(Blocked):
            propose("ministral-3:3b", "password=demo", (), "function f(){}")
        with self.assertRaises(Blocked):
            propose("remote:cloud", "Fix", (), "function f(){}")
        with self.assertRaises(Blocked):
            check("../file.js", b"", TEST, "")

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live_python(self):
        source = b"def add(a,b): return a+b"
        test = ("import unittest, calc\nclass Tests(unittest.TestCase):\n"
                "    def test_sum(self): self.assertEqual(calc.add(3, 4), 7)")
        self.assertEqual(check("calc.py", source, "test_calc.py", test)["exit_code"], 0)
        with self.assertRaises(Blocked):
            check("calc.py", source, "test_calc.py", "import calc")

    @unittest.skipUnless(os.getenv("GRAPHSYNC_LOCAL_REVIEW_SMOKE") == "1", "Local model and Docker opt-in")
    def test_live(self):
        self.assertEqual(check(PATH, SOURCE.encode(), TEST, CHECK)["exit_code"], 1)
        result = self.review()
        self.assertTrue(result.created)
        self.assertEqual(self.git("rev-parse", result.branch_ref), result.commit_sha)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.scope.commit_sha)
        self.assertIn('"exit_code": 0', self.output.getvalue())
