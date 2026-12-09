"""Scrubbed subprocess environments that still boot Python on every platform.

Host scenario fixtures deliberately clear the ambient environment so a developer's
tooling cannot make a case pass. Four facts about Windows break a naive scrub:
a child `python.exe` aborts in `_Py_HashRandomization_Init` unless `SystemRoot` is
present, `os.defpath` has no Git install directory so `git` and `sh` — which the
fixtures themselves execute — cannot be resolved and neither can the `powershell.exe`
a merged Windows hook command starts with, and a scrubbed environment has no home
directory for `Path.home()` to fall back on.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

# Required by the Windows C runtime to load a freshly started interpreter.
BOOT_VARS = ("SystemRoot", "COMSPEC", "PATHEXT")


@contextmanager
def isolated_settings():
    """Keep Git integrations and personal workflow settings out of synthetic repositories."""
    with tempfile.TemporaryDirectory(prefix="helix-test-settings-") as settings, patch.dict(os.environ, {
        "HELIXHARNESS_WORKFLOW_HOME": settings,
        # A developer's hooks or trace2 listener may write into .git after Git exits.
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_COUNT": "0",
        "GIT_TRACE2_EVENT": "0",
    }):
        os.environ.pop("GIT_CONFIG_PARAMETERS", None)
        yield


class IsolatedSettingsTestCase(unittest.TestCase):
    """Use the same isolation when a fixture runs outside the bundled test runner."""

    def run(self, result=None):
        with isolated_settings():
            return super().run(result)


def boot_vars() -> dict[str, str]:
    """Environment entries a Windows child interpreter needs to start at all."""
    return {key: os.environ[key] for key in BOOT_VARS if key in os.environ}


def toolchain_dirs() -> list[str]:
    """Directories holding the `git`/`sh` binaries the fixtures invoke.

    POSIX resolves both through `os.defpath`; on Windows they live inside the Git
    installation, so the layout is discovered from the ambient `git` instead of a
    hardcoded path. The Windows `sh` stub in `WindowsApps` starts WSL and is never
    usable here, so only Git-provided directories are returned.
    """
    if os.name != "nt":
        return []
    git = shutil.which("git")
    if not git:
        return []
    directories, current = [], Path(git).resolve().parent
    for _ in range(4):
        for candidate in (current, current / "bin", current / "usr" / "bin"):
            if (candidate / "git.exe").is_file() or (candidate / "sh.exe").is_file():
                if str(candidate) not in directories:
                    directories.append(str(candidate))
        if not current.parent or current.parent == current:
            break
        current = current.parent
    return directories


def home_vars(home: Path | str) -> dict[str, str]:
    """Environment entries that point `Path.home()` at `home`.

    Windows `expanduser` reads `USERPROFILE` and never falls back to `HOME`, so a
    sandboxed home needs both keys: with only `HOME` set, `Path.home()` raises
    `Could not determine home directory`, while an unset `HOME` silently resolves
    to the developer's real home through the password database.
    """
    value = str(home)
    return {"HOME": value, "USERPROFILE": value}


def cli_stub(path: Path, body: str) -> Path:
    """Write a fixture host CLI that the platform can actually start.

    POSIX honours the shebang line, and the update hosts resolve bare command
    names through `shutil.which`. Windows CreateProcess only appends `.exe`, so
    a shebang-only stub is invisible there: the host command fails to start and
    the version cache is never written. The `.cmd` wrapper is what PATHEXT finds.
    """
    path.write_text("#!" + sys.executable + "\n" + body, encoding="utf-8")
    path.chmod(0o700)
    if os.name == "nt":
        wrapper = path.parent / (path.name + ".cmd")
        wrapper.write_text('@"' + sys.executable + '" "' + str(path) + '" %*\n', encoding="utf-8")
    return path


def powershell_dirs() -> list[str]:
    """Directory holding `powershell.exe`, which shipped Windows hook commands start with.

    A scrubbed PATH can only keep `System32`, and PowerShell lives two levels
    deeper, so a fixture that runs the merged Windows command cannot even start
    the launcher a real user terminal always finds.
    """
    if os.name != "nt":
        return []
    root = os.environ.get("SystemRoot") or os.environ.get("windir")
    if not root:
        return []
    candidate = Path(root) / "System32" / "WindowsPowerShell" / "v1.0"
    return [str(candidate)] if (candidate / "powershell.exe").is_file() else []


def search_path() -> str:
    """Minimal PATH: the test interpreter, the fixture binaries, the platform defaults."""
    parts = [str(Path(sys.executable).parent), *toolchain_dirs(), *powershell_dirs(), os.defpath]
    seen, ordered = set(), []
    for part in parts:
        if part and part not in seen:
            seen.add(part)
            ordered.append(part)
    return os.pathsep.join(ordered)
