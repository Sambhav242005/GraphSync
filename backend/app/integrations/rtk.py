"""Version-only RTK probe. Command execution is a separate verification task."""

import hashlib
from pathlib import Path
import re
from shutil import which
import subprocess
import sys

from .health import Probe

PINNED_VERSION = "1.2.0"
WINDOWS_EXECUTABLE_SHA256 = "3eefef1010cb3aa77a20b51a4d185f85c7d9fee0647607f5fa9c20cbd8b4bed2"


def probe_rtk() -> Probe:
    # Windows uses the explicitly pinned package artifact; other hosts remain unavailable.
    if sys.platform != "win32":
        return Probe("rtk", "unavailable", "No RTK executable checksum is pinned for this platform.")
    found = which("rtk.exe")
    if found is None:
        return Probe("rtk", "unavailable", "The pinned RTK executable was not found on PATH.")
    try:
        binary = Path(found).resolve(strict=True)
        with binary.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
        if digest != WINDOWS_EXECUTABLE_SHA256:
            return Probe("rtk", "unavailable", "The executable checksum does not match the pin.")
        result = subprocess.run(
            [str(binary), "--version"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return Probe("rtk", "unavailable", "The version probe could not complete.")
    version = re.fullmatch(r"rtk (\d+\.\d+\.\d+)", result.stdout.strip())
    if result.returncode != 0 or version is None or version[1] != PINNED_VERSION:
        return Probe("rtk", "unavailable", "The version probe did not confirm the pinned release.")
    return Probe("rtk", "available", "The pinned executable passed its version probe.", PINNED_VERSION)
