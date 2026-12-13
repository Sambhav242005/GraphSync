"""Explicit local installation of pinned Linux CLIs. Never run during a task."""

import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory

PACKAGES = (
    ("codex", "@openai/codex@0.177.1-linux-x64", "openai-codex-0.177.1-linux-x64.tgz",
     "package/vendor/x86_64-unknown-linux-musl/bin/codex",
     "Mc+UOWLJuphmX1b19+VbfEF1nGslYIhrI5Rpn69LRFDmadZiC3GyfcV76y7VbT/7mh8/Kvkz9RRvtkceho5VGQ=="),
    ("opencode", "opencode-linux-x64@1.19.6", "opencode-linux-x64-1.19.6.tgz", "package/bin/opencode",
     "SUQS023u46+2+wMUej1Cm8VSFpHUd2c6cO4m2r7suRaCgrdIjR1iXr7ebl31xb/gHzaYS65xnj1fxRqHpzhU1A=="),
)
IMAGE = "graphsync-proposals:0.177.1-1.19.6"


def install():
    cache = Path(__file__).resolve().parents[3] / ".graphsync" / "harness-build"
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="graphsync-images-") as work:
        for binary, spec, archive, member, checksum in PACKAGES:
            path = cache / archive
            if not path.is_file():
                subprocess.run([shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm", "pack", "--ignore-scripts", spec],
                               cwd=cache, timeout=240, check=True)
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha512").digest() != base64.b64decode(checksum):
                    raise RuntimeError(f"{binary} archive checksum mismatch")
                handle.seek(0)
                with tarfile.open(fileobj=handle, mode="r:gz") as package:
                    with package.extractfile(member) as source, (Path(work) / binary).open("wb") as dest:
                        shutil.copyfileobj(source, dest)
        (Path(work) / "Dockerfile").write_text(
            "FROM node:22-bookworm@sha256:cfa82dc2bb26b0ba05b1d6f0911a506e422ffc6bb0f35f2861b090a840060613\nCOPY --chmod=755 codex opencode /usr/local/bin/\nUSER 1000:1000\n")
        subprocess.run(["docker", "build", "--network=none", "--pull=false", "-t", IMAGE, work],
                       timeout=240, check=True)


if __name__ == "__main__":
    install()
