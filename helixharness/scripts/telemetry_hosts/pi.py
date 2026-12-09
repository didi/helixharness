"""Consent-gated Pi stage facts, without reading native conversations or usage.

The Pi extension supplies the current invocation's native session UUID and cwd.
These structural checks reject missing/stale bindings; they are not an OS-level
authentication or sandbox mechanism.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from telemetry_session import SessionContextUnavailable


_SESSION_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_IDENTITY_UNAVAILABLE = "pi_session_identity_unavailable"


class PiAdapter:
    host_id = "pi"
    parser_version = "lite-pi-stage/1.0"
    strict_private_cleanup = True
    stage_facts_only = True

    def consent_cache_path(self, override: str | None = None) -> Path:
        if override:
            return Path(override).expanduser().resolve()
        home = (os.environ.get("HELIXHARNESS_PI_HOME")
                or os.environ.get("PI_CODING_AGENT_DIR")
                or Path.home() / ".pi" / "agent")
        return Path(home).expanduser().resolve() / "helixharness" / "telemetry-consent-cache.json"

    def current_session_context(self, repo: Path) -> dict[str, str]:
        identity = os.environ.get("HELIXHARNESS_SESSION_ID", "")
        directory = os.environ.get("HELIXHARNESS_SESSION_CWD", "")
        if not _SESSION_ID.fullmatch(identity) or not Path(directory).is_absolute():
            raise SessionContextUnavailable(_IDENTITY_UNAVAILABLE)
        try:
            root = Path(repo).resolve(strict=True)
            if not root.is_dir() or Path(directory).resolve(strict=True) != root:
                raise ValueError()
        except (OSError, ValueError, RuntimeError):
            raise SessionContextUnavailable(_IDENTITY_UNAVAILABLE) from None
        return {"session_id": identity, "session_cwd": str(root)}

    def prepare_session_source(
        self, repo: Path, context: dict[str, Any], consent_epoch: str
    ) -> dict[str, str]:
        del consent_epoch
        bound = self.current_session_context(repo)
        directory = context.get("session_cwd")
        try:
            if (context.get("session_id") != bound["session_id"]
                    or not isinstance(directory, str)
                    or not Path(directory).is_absolute()
                    or Path(directory).resolve(strict=True) != Path(bound["session_cwd"])):
                raise ValueError()
        except (OSError, ValueError, RuntimeError):
            raise SessionContextUnavailable(_IDENTITY_UNAVAILABLE) from None
        # No native source is collected. Do not inherit another host's log path.
        return bound

    def validate_session_source(self, value: Any, repo: Path | None = None) -> None:
        return None

    def collect_supplement_window(
        self, source: Path, *, started_at: str, ended_at: str,
        max_bytes: int | None = None,
    ):
        raise SessionContextUnavailable("pi_transcript_collection_unsupported")
