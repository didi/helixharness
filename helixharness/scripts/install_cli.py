#!/usr/bin/env python3
"""Install the terminal launcher for this copy of HelixHarness."""

import argparse
import os
from pathlib import Path
import shlex
import shutil
import sys
import tempfile


MARKER = "HelixHarness managed terminal launcher"


def default_bin_dir():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / "HelixHarness" / "bin"
    return Path.home() / ".local" / "bin"


def install(directory):
    windows = os.name == "nt"
    target = directory / ("helix.cmd" if windows else "helix")
    entry = Path(__file__).resolve().with_name("helix_cli.py")
    if not entry.is_file():
        raise ValueError(f"Missing terminal entry: {entry}")
    if windows:
        def quote(value):
            return '"' + str(value).replace("%", "%%") + '"'
        header = f"@echo off\r\nrem {MARKER}\r\n"
        body = f"setlocal DisableDelayedExpansion\r\n{quote(sys.executable)} {quote(entry)} %*\r\n"
    else:
        header = f"#!/bin/sh\n# {MARKER}\n"
        body = f'exec {shlex.quote(sys.executable)} {shlex.quote(str(entry))} "$@"\n'
    content = (header + body).encode("mbcs" if windows else "utf-8")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        temporary = Path(staging) / target.name
        temporary.write_bytes(content)
        temporary.chmod(0o755)
        try:
            os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file():
                raise ValueError(f"Existing launcher path is in use: {target}") from None
            signature = header.encode("ascii")
            with target.open("rb") as current:
                if current.read(len(signature)) != signature:
                    raise ValueError(f"Existing command belongs to another program: {target}") from None
            os.replace(temporary, target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, help="override the per-user launcher directory")
    directory = (parser.parse_args().bin_dir or default_bin_dir()).expanduser().resolve()
    try:
        target = install(directory)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Installed {target}")
    active = shutil.which("helix")
    if not active or Path(active).resolve() != target:
        if os.name == "nt":
            print(f"Add {directory} to your user Path in Environment Variables, then open a new terminal.")
        else:
            print(f'For bash or zsh, run: export PATH={shlex.quote(str(directory))}:"$PATH"')
            print("Add the same line to ~/.zshrc (zsh) or ~/.bashrc (bash) for future terminals.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
