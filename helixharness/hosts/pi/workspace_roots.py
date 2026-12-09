"""Expose only canonical registered workspace roots to the Pi job runtime."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from workspace import load_registry

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True)
    args = parser.parse_args()
    root = Path(args.repo_root).resolve(strict=True)
    registry = root / "helixharness.workspace.yaml"
    try:
        repositories = load_registry(root) if registry.exists() else {}
        print(json.dumps({"python_executable": sys.executable,
                          "roots": [str(root), *map(str, repositories.values())],
                          "repositories": {key: str(value) for key, value in repositories.items()}}))
    except (ValueError, OSError) as error:
        print(json.dumps({"error": "pi_workspace_registry_invalid", "message": str(error)}))
        raise SystemExit(2)
