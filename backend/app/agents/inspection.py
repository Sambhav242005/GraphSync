"""Operator-initiated verification of one committed revision. No browser-supplied commands."""

from pathlib import Path
import subprocess
from threading import Lock

from app.projects.service import ProjectError, ProjectService

from .local import Blocked, local_docker
from .project_checks import discover, fingerprint, provision, run_project, snapshot
from .repository import check, digest, inventory, test_kind
from .verification import Trace, VerificationService


class Inspections:
    def __init__(self, db):
        self.db = db
        self.service = VerificationService(db)
        self.lock = Lock()
        self.jobs = {}

    def history(self, project, scope, candidate=None):
        with self.lock:
            status = None if candidate else self.jobs.get((project, scope.snapshot_id))
        view = self.service.history(project, scope, candidate)
        return view.model_copy(update={"activity": status})

    def start(self, project, command, background):
        view = self.service.history(project, command)
        key = project, view.scope.id
        with self.lock:
            if self.jobs:
                raise ProjectError("checks_busy", "Another manual verification is running. Check back after it finishes.")
            with self.db.transaction(project) as repos:
                root = repos.projects.get().repo_root
                if not repos.snapshots.get(view.scope.id):
                    repos.snapshots.add(view.scope)
            self.jobs[key] = "Reading the committed revision"
            background.add_task(self._inspect, view.scope, root)
            return view.model_copy(update={"activity": self.jobs[key]})

    def _inspect(self, scope, root):
        key = scope.project_id, scope.id

        def progress(message):
            with self.lock:
                self.jobs[key] = message

        trace, problem, phase = Trace(), None, "revision"
        inputs = digest({"commit": scope.commit_sha})
        try:
            try:
                ProjectService(self.db).board(*key, scope.ref, scope.commit_sha)
                files = snapshot(Path(root), scope.commit_sha)
                inputs = fingerprint(files)
                plan = discover(files)
                tests = any(kind == "test" for _, kind, _ in plan.commands)
                standalone = not plan.commands and not plan.installs and any(test_kind(p) for p in files)
                if standalone:
                    _, selected = inventory(root, scope.commit_sha)
                    _, results = check(selected, {}, progress=progress, trace=trace)
                    if not results:
                        raise Blocked("No supported checks found for this revision.")
                if not tests and not plan.preview and not standalone:
                    raise Blocked("No supported tests or web preview found for this revision.")
                if tests or plan.preview:
                    if not tests and not standalone:
                        phase = "preview"
                    progress("Preparing isolated dependencies")
                    with local_docker() as docker:
                        image = provision(docker, plan)
                        progress("Running project checks and capturing previews" if plan.preview else
                                 "Running project checks")
                        run_project(files, plan, image, docker, trace=trace, preview_only=not tests)
                    if phase == "preview" and not trace.frames:
                        problem = "Unable to capture this page. Check the build output and preview limits."
            except (Blocked, ProjectError) as error:
                problem = str(error)
                trace.error(error)
            except (ValueError, OSError, subprocess.SubprocessError):
                problem = "Unable to run isolated checks. Check the repository, Docker and available resources."
                trace.error(Blocked(problem))
            self.service.record(scope.project_id, scope.id, phase, inputs, trace, problem=problem)
        finally:
            with self.lock:
                self.jobs.pop(key, None)
