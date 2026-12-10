"""Pi argument adaptation for the canonical read-only Status implementation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import sys

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))
from project_status import snapshot  # noqa: E402
from cli_stdio import configure_utf8_stdio  # noqa: E402


def parse_arguments(text: str) -> tuple[str | None, bool]:
    words = shlex.split(text, posix=True)
    feature = None
    completed = False
    for word in words:
        if word == "--completed" and not completed:
            completed = True
        elif word.startswith("-") or feature is not None:
            raise ValueError("status accepts one feature and one --completed flag")
        else:
            feature = word
    return feature, completed


def main() -> int:
    configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--arguments", default="")
    args = parser.parse_args()
    try:
        feature, completed = parse_arguments(args.arguments)
        result = snapshot(Path(args.repo_root), feature, completed=completed)
        result["query"] = {"feature": feature, "completed": completed}
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "reason": "pi_status_failed", "message": str(error)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
