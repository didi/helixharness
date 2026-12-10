"""Install a Git checkout with Antigravity-specific subagent tool declarations."""

import subprocess
import sys
import tempfile
from pathlib import Path


def prepare_plugin(checkout: Path, staging: Path) -> Path:
    # Export only versioned plugin files, with Unix launchers usable on Linux.
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "helixharness"], cwd=checkout)
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "checkout-index", "-z", "--stdin",
         f"--prefix={staging.resolve().as_posix()}/"],
        cwd=checkout, input=files, check=True,
    )
    plugin = staging / "helixharness"
    for role in (plugin / "agents").glob("*.md"):
        source = role.read_text(encoding="utf-8")
        opening, metadata, body = source.split("---\n", 2)
        if opening or "\ntools:" in metadata:
            raise ValueError(f"Unexpected role frontmatter in {role.name}")
        tools = ["read_file", "write_file", "edit_file", "run_command"]
        if role.stem in {"init-frontend-bootstrap", "init-service-bootstrap", "init-workspace-bootstrap"}:
            tools.append("invoke_subagent")
        tool_list = "".join(f"  - {tool}\n" for tool in tools)
        role.write_text(f"---\n{metadata}tools:\n{tool_list}---\n{body}", encoding="utf-8", newline="\n")
    return plugin


def main() -> None:
    checkout = Path(__file__).resolve().parents[3]
    with tempfile.TemporaryDirectory(prefix="helix-antigravity-") as staging:
        plugin = prepare_plugin(checkout, Path(staging))
        for action in ("validate", "install"):
            subprocess.run(["agy", "plugin", action, str(plugin)], check=True)


if __name__ == "__main__":
    try:
        main()
    except FileNotFoundError as exc:
        sys.exit(f"Missing executable or file: {exc.filename}")
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
