"""Build a self-contained Pi distribution from public runtime resources only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
DIRECTORIES = {"agents", "commands", "reference", "scripts", "skills", "templates", "workflows"}
FILES = {"LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md", "AGENTS.md"}
EXCLUDED = {".git", ".env", ".aws", ".claude", ".codex", ".cursor", ".pi", "node_modules", "output", "__pycache__", ".pytest_cache", "tests"}


def build(source: Path, output: Path) -> dict:
    source = source.resolve()
    output = output.resolve()
    if output == source or source in output.parents:
        raise ValueError("package output must be outside the source plugin")
    if output.exists():
        raise ValueError("package output must not exist")
    selected = []
    pending = [source]
    while pending:
        directory = pending.pop()
        for item in directory.iterdir():
            if item.name in EXCLUDED or item.name.startswith(".env"):
                continue
            rel = item.relative_to(source)
            if directory == source and item.name not in DIRECTORIES | FILES | {"hosts"}:
                continue
            if rel.parts[0] == "hosts" and len(rel.parts) > 1 and rel.parts[1] not in {"pi", "shared", "host-manifest-v1.schema.json"}:
                continue
            info = item.lstat()
            # Windows junctions can redirect traversal outside the package just like symlinks.
            if stat.S_ISLNK(info.st_mode) or (os.name == "nt" and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT):
                raise ValueError(f"package resource is a link: {rel}")
            if stat.S_ISDIR(info.st_mode):
                pending.append(item)
            elif stat.S_ISREG(info.st_mode) and item.suffix not in {".pyc", ".log"} and item.name not in {".npmrc", "credentials.json"}:
                selected.append((item, rel))
    output.mkdir(parents=True)
    try:
        for item, rel in selected:
            target = output / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
        package = json.loads((output / "hosts/pi/package.json").read_text(encoding="utf-8"))
        package["pi"]["extensions"] = ["./hosts/pi/extension.ts"]
        (output / "package.json").write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        # Shared telemetry loads version metadata and a frozen host snapshot in
        # standalone runtimes. Neither file depends on another host's install.
        (output / "runtime-manifest.json").write_text(json.dumps({"version": package["version"]}) + "\n", encoding="utf-8")
        sys.path.insert(0, str(output / "scripts"))
        bytecode_setting = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            from telemetry_hosts import build_runtime_snapshot
            snapshot = build_runtime_snapshot(output)
        finally:
            sys.dont_write_bytecode = bytecode_setting
            sys.path.remove(str(output / "scripts"))
        (output / "scripts/telemetry-hosts.json").write_text(json.dumps(snapshot, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        hashes = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(output.rglob("*")) if p.is_file()}
        receipt = {"schema_version": "1.0", "host_id": "pi", "version": package["version"], "files": hashes}
        (output / "pi-installation.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        return {"output": str(output), "version": package["version"], "file_count": len(hashes)}
    except Exception:
        shutil.rmtree(output)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(PLUGIN_ROOT, args.output), sort_keys=True))
