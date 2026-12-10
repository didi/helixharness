#!/usr/bin/env python3
"""Open the HelixHarness workflow editor in the default browser."""

import argparse
from pathlib import Path

from workflow_plugins_cli import main as workflow_main


def main():
    parser = argparse.ArgumentParser(prog="helix", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    workflow = commands.add_parser("workflow", help=__doc__)
    workflow.add_argument("project", nargs="?", type=Path,
                          help="Git project directory (omit for personal settings)")
    workflow.add_argument("--port", type=int, help="port to use when starting the local service")
    args = parser.parse_args()
    command = []
    if args.project is not None:
        project = args.project.expanduser()
        if not project.is_dir():
            parser.error(f"project directory does not exist: {project}")
        command.extend(["--repo-root", str(project.resolve())])
    command.append("configure")
    if args.port is not None:
        if not 1 <= args.port <= 65535:
            parser.error("port must be between 1 and 65535")
        command.extend(["--port", str(args.port)])
    return workflow_main(command)


if __name__ == "__main__":
    raise SystemExit(main())
