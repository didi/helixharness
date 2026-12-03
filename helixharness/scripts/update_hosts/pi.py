"""Pi installation version facts; no automatic update or host detection adapter."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .base import UpdateHostError


def plugin_version(plugin_root: Path) -> str:
    """Read only the Pi metadata inside this bound Helix installation.

    The shared root package.json belongs to OpenCode in source installations;
    the Pi distribution manifest is the same resource in source and built bundles.
    Do not search other host manifests, caches or npm installations as fallback.
    """
    try:
        root = Path(plugin_root).resolve(strict=True)
        metadata = root / "hosts" / "pi" / "package.json"
        entry = root / "hosts" / "pi" / "extension.ts"
        if metadata.is_symlink() or entry.is_symlink():
            raise ValueError()
        for path in (metadata, entry):
            if not path.is_file() or not path.resolve(strict=True).is_relative_to(root):
                raise ValueError()
        package = json.loads(metadata.read_text(encoding="utf-8"))
        version = package.get("version") if isinstance(package, dict) else None
        if (not isinstance(package, dict)
                or package.get("name") != "helixharness-pi"
                or not isinstance(package.get("pi"), dict)
                or package["pi"].get("extensions") != ["./extension.ts"]
                or not isinstance(version, str)
                or not re.fullmatch(r"\d+\.\d+\.\d+", version)):
            raise ValueError()
        return version
    except (OSError, ValueError, RuntimeError):
        raise UpdateHostError("Pi package version is unavailable") from None
