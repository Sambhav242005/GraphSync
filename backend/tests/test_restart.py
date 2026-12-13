"""Two isolated workers, two precise crash points, and a separate API process for recovery."""

from contextlib import contextmanager, nullcontext
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from secrets import token_hex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from time import monotonic, sleep
import unittest
from uuid import UUID, uuid4

from app.db import Database


def serve(path, token, interrupt, live, mode):
    import socket
    import uvicorn

    from app.agents import repository
    from app.main import app

    os.environ.update(GRAPHSYNC_DB_PATH=str(path / "test.sqlite3"), GRAPHSYNC_API_TOKEN=token,
                      GRAPHSYNC_SYSTEM1="codex" if live else "local")
    native, record = repository.codex_json, repository.record_check
    # Exit only this disposable test process, with the worker locks and API still held.
    crash = Barrier(2, action=lambda: os._exit(77), timeout=150)

    def turn(schema, prompt, content, *, session):
        if live:
            result = native(schema, prompt, content, session=session)
        else:
            session.replayed = bool(session.resume and not session.thread_id)
            if session.replayed:
                session.thread_id, session.turn_id = session.resume["thread"], session.resume["turn_id"]
            else:
                session.thread_id = session.thread_id or str(uuid4())
                session.turn_id = str(uuid4())
                session.model = "offline-fixture"
                session.persist(True)
            before, after = "a - b", "a + b"
            if mode == "repair" and content["task"] == "Sum Beta":
                if content["feedback"]:
                    assert "Expected sum" in content["feedback"]
                    before = "a * b"
                else:
                    after = "a * b"
            result = schema(question="", reads=[], edits=[{"path": "math.js", "before": before, "after": after}])
        if interrupt and content["task"] == "Sum Alpha":
            session.close()
            crash.wait()
        return result

    def finish(db, project, scope, task, attempt, report):
        target = "repository_failure" if mode == "repair" else "repository_check"
        if interrupt and task.title == "Sum Beta" and report["kind"] == target:
            crash.wait()
        return record(db, project, scope, task, attempt, report)

    if not live:
        repository.local_docker = nullcontext
        def check(_, payload, python):
            if b"a * b" in payload:
                return {"exit_code": 1, "stdout": "Expected sum"}
            return {"exit_code": 0, "stdout": "Offline test fixture"}

        repository._run_check = check
    if interrupt or not live:
        repository.codex_json = turn
        repository.record_check = finish
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, proxy_headers=False))

        def monitor():
            while not server.started and not server.should_exit:
                sleep(0.05)
            (path / "port").write_text(str(sock.getsockname()[1]))
            while not (path / "stop").exists():
                sleep(0.1)
            server.should_exit = True

        Thread(target=monitor, daemon=True).start()
        server.run(sockets=[sock])


class RestartTest(unittest.TestCase):
    @contextmanager
    def api(self, root, *, interrupt, live, mode):
        token = token_hex(32)
        port = root / "port"
        port.unlink(missing_ok=True)
        (root / "stop").unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GRAPHSYNC_", "GIT_"))}
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
        with subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), str(root),
                               str(int(interrupt)), str(int(live)), mode], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as child:
            try:
                child.stdin.write(token.encode() + b"\n")
                child.stdin.close()
                deadline = monotonic()+40
                while (not port.exists() or not port.stat().st_size) and monotonic() < deadline and child.poll() is None:
                    sleep(0.1)
                self.assertTrue(port.exists(), "Test server failed to start")
                number = int(port.read_text())

                def send(path, body=None, **headers):
                    client = HTTPConnection("127.0.0.1", number, timeout=60)
                    try:
                        client.request("POST" if body is not None else "GET", "/api/v1/projects"+path,
                                       json.dumps(body) if body is not None else None, headers={
                                           "Authorization": "Bearer "+token, "Content-Type": "application/json", **headers})
                        response = client.getresponse()
                        payload = json.loads(response.read())
                        self.assertIn(response.status, (200, 201, 202), payload.get("message") if isinstance(payload, dict) else None)
                        return payload
                    finally:
                        client.close()

                yield send, child
            finally:
                if child.poll() is None:
                    (root / "stop").touch()
                    try:
                        child.wait(30)
                    except subprocess.TimeoutExpired:
                        child.terminate()
                        child.wait(10)

    def exercise(self, *, live, mode="success"):
        root = Path(self.enterContext(TemporaryDirectory()))
        repo = root / "repo"
        repo.mkdir()

        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=tests@example.invalid", *args],
                           cwd=repo, env=env, check=True, capture_output=True, timeout=12)

        git("init", "-b", "main")
        (repo / "math.js").write_text("function add(a, b) { return a - b; }\nmodule.exports = add;\n")
        (repo / "math.test.cjs").write_text("require('assert').equal(require('./math.js')(4, 3),7);\n")
        git("add", ".")
        git("commit", "-m", "Base")
        for ref in ("alpha", "beta"):
            git("branch", ref)
        tasks = [{"id": str(uuid4()), "harness":"codex", "title":"Sum "+name,
                  "target_ref":"refs/heads/"+name.lower(),
                  "acceptance":["Fix add in math.js to return the sum and keep its API."]} for name in ("Alpha","Beta")]
        with self.api(root, interrupt=True, live=live, mode=mode) as (send, child):
            project = send("", {"repo_root":str(repo), "integration_ref":"refs/heads/main", "goal":"Addition"})
            base = "/" + project["id"]
            plan = send(base+"/plans", {"requirements":"Correct arithmetic", "tasks":tasks})
            approval = send(base+"/plans/"+plan["id"]+"/approve", {"expected_version":plan["version"]})
            send(base+"/runs", {"plan_id":plan["id"], "expected_version":approval["version"]},
                 **{"Idempotency-Key":str(uuid4())})
            scopes = {s["ref"]: {"ref":s["ref"], "snapshot_id":s["id"], "commit_sha":s["commit_sha"]}
                      for s in send(base+"/branches")["snapshots"]}
            request = dict(scopes["refs/heads/main"], all_branches=True)
            view = send(base+"/workers", dict(request, action="inspect"))
            self.assertEqual(len(view["items"]), 2)
            send(base+"/workers", dict(request, action="schedule", expected=view["revision"]))
            self.assertEqual(child.wait(220 if live else 65), 77)

        database = Database(root / "test.sqlite3")
        with database.read(UUID(project["id"])) as repos:
            attempts = {str(a.task_id):a for a in repos.attempts.list()}
            self.assertEqual({a.state for a in attempts.values()}, {"running"})
            self.assertEqual(len(attempts), 2)
            sessions = {key:repos.workers.load(a.id)["thread"] for key, a in attempts.items()}
            self.assertEqual(len(set(sessions.values())), 2)
            beta = attempts[tasks[1]["id"]]
            completed, = repos.verification.recent(repos.snapshots.get(beta.snapshot_id))
            self.assertEqual(completed.state, "failed" if mode == "repair" else "passed")
            self.assertIsNotNone(completed.recovery_hash)
        if mode == "tamper":
            with database.transaction(UUID(project["id"])) as repos:
                payload = repos.workers.load(beta.id)
                payload["verified"]["data"]["checks"][0]["exit_code"] = 3
                repos.workers.save(beta, payload)

        with self.api(root, interrupt=False, live=live, mode=mode) as (send, _):
            for task in tasks:
                scope = scopes[task["target_ref"]]
                deadline = monotonic() + (180 if live else 45)
                while True:
                    worker, = send(base + "/workforce", scope)["workers"]
                    if worker["phase"] not in ("running","recovering","interrupted") or monotonic() >= deadline:
                        break
                    sleep(0.4)
                if mode == "tamper" and task["id"] == str(beta.task_id):
                    self.assertEqual(worker["phase"], "failed", worker.get("progress"))
                    self.assertIn("did not match", worker["progress"])
                    continue
                self.assertEqual(worker["phase"], "review", worker.get("progress"))
                self.assertEqual(worker["resumes"], 1)
                self.assertEqual(worker["attempt_id"], str(attempts[task["id"]].id))
                self.assertEqual({r["status"] for r in worker["receipts"]}, {"returned"})
                self.assertEqual(len(worker["receipts"]), len({r["provider_turn"] for r in worker["receipts"]}))
                review = send(base + "/tasks/"+task["id"]+"/harness", dict(
                    scope, action="review", expected_version=worker["version"], harness="codex"))
                self.assertIn("+", review["patch"])
        with database.read(UUID(project["id"])) as repos:
            self.assertFalse(repos.workers.queue())
            self.assertEqual(len(repos.attempts.list()), 2)
            for key, original in attempts.items():
                current = repos.attempts.get(original.id)
                self.assertEqual(current.session_id, sessions[key])
                self.assertIsNone(repos.workers.load(current.id))
                records = repos.verification.recent(repos.snapshots.get(current.snapshot_id))
                self.assertEqual(sum(r.state == "passed" for r in records), 1, "Completed checks were repeated")
                self.assertEqual(sum(r.state == "failed" for r in records), int(mode == "repair" and original == beta))
                if original == beta:
                    self.assertIn(completed, records)
                    if mode == "tamper":
                        self.assertIsNone(repos.local_proposals.get(current.id))
        self.assertIn("a - b", (repo/"math.js").read_text())

    def test_process_restart_keeps_both_attempts_without_repeating_completed_checks(self):
        self.exercise(live=False)

    def test_failed_check_resumes_with_its_diagnostic_and_one_repair(self):
        self.exercise(live=False, mode="repair")

    def test_changed_result_cannot_authorize_proposal(self):
        self.exercise(live=False, mode="tamper")

    @unittest.skipUnless(os.getenv("GRAPHSYNC_RESTART_SMOKE") == "1", "Signed-in Codex and Docker opt-in")
    def test_signed_in_restart(self):
        self.exercise(live=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.stdin.readline().strip(), bool(int(sys.argv[2])), bool(int(sys.argv[3])), sys.argv[4])
