#!/usr/bin/env python3
"""Read and lease consent for HelixHarness Lite telemetry."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import unquote, urlparse

from telemetry_hosts import (
    get_host_adapter,
    normalize_host_id,
    supported_host_ids,
)


SCHEMA_VERSION = "1.0"
PROJECT_KEY_PATTERN = re.compile(r"^prj_[0-9a-f]{16}$")
CONSENT_EPOCH_PATTERN = re.compile(r"^cep_[0-9a-f]{24}$")
CACHE_LOCK_TIMEOUT_SECONDS = 5.0

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class ConsentError(ValueError):
    pass


class ConsentLeaseUnavailable(ConsentError):
    pass


class ConsentDeadlineExceeded(ConsentError):
    """Optional caller budget expired; this is never an authorization result."""


def _remaining(deadline: float | None) -> float:
    if deadline is None:
        return 1.0
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ConsentDeadlineExceeded("consent operation deadline exceeded")
    return remaining


def _timestamp(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _git(repo: Path, *args: str, deadline: float | None = None) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            timeout=min(1.0, _remaining(deadline)),
        )
    except subprocess.TimeoutExpired as exc:
        if deadline is not None:
            # A slow remote lookup is not evidence of a local-only repository.
            raise ConsentDeadlineExceeded("consent Git lookup timed out") from exc
        return ""
    except OSError as exc:
        if deadline is not None:
            raise ConsentError("consent Git lookup unavailable") from exc
        return ""
    except subprocess.CalledProcessError:
        return ""
    return os.fsdecode(result.stdout).strip()


def _repo_root(value: str | Path, *, deadline: float | None = None) -> Path:
    candidate = Path(value).expanduser().resolve()
    options = {"deadline": deadline} if deadline is not None else {}
    root = _git(candidate, "rev-parse", "--show-toplevel", **options)
    if root:
        return Path(root).resolve()
    for current in (candidate, *candidate.parents):
        if (current / ".git").exists():
            return current
    raise ConsentError(f"not a Git repository: {candidate}")


def _normalized_remote(value: str) -> str:
    """Canonical remote identity shared by the consent writer and reader.

    IPv6 literals keep their brackets. Without them, appending a
    non-default port makes [2001:db8::1]:2222 indistinguishable from the
    host [2001:db8::1:2222], so one project's consent would cover the
    other. Bracketing unconditionally also means a grant stored under the
    old ambiguous identity matches neither project instead of being
    carried over to one of them.
    """
    remote = value.strip()
    if not remote:
        return ""
    scp_ipv6 = re.match(r"^(?:[^@/]+@)?(\[[^\]]+\]):(.*)$", remote, re.DOTALL)
    if "://" not in remote and scp_ipv6 and not remote.startswith(("/", "./", "../")):
        host = scp_ipv6.group(1).lower()
        normalized_path = scp_ipv6.group(2)
    elif "://" not in remote and ":" in remote and not remote.startswith(("/", "./", "../")):
        authority, path = remote.split(":", 1)
        host = authority.rsplit("@", 1)[-1].lower()
        normalized_path = path
    else:
        parsed = urlparse(remote)
        if not parsed.scheme or not parsed.hostname:
            return f"local:{Path(remote).expanduser().resolve()}"
        host = parsed.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        default_port = {"http": 80, "https": 443, "ssh": 22, "git": 9418}.get(parsed.scheme.lower())
        try:
            port = parsed.port
        except ValueError:
            return f"opaque:{remote}"
        if port and port != default_port:
            host = f"{host}:{port}"
        normalized_path = unquote(parsed.path)
    normalized_path = normalized_path.strip("/")
    if normalized_path.endswith(".git"):
        normalized_path = normalized_path[:-4]
    return f"remote:{host}/{normalized_path}"


def project_fingerprint(repo: Path, *, deadline: float | None = None) -> str:
    options = {"deadline": deadline} if deadline is not None else {}
    remote = _git(repo, "remote", "get-url", "origin", **options)
    identity = _normalized_remote(remote) if remote else f"local:{repo.resolve()}"
    digest = hashlib.sha256(f"helixharness-project-v1\0{identity}".encode()).hexdigest()[:16]
    return f"prj_{digest}"


def _scope(value: Any, label: str) -> dict[str, Any] | None:
    if value == {}:
        return None
    if not isinstance(value, dict):
        raise ConsentError(f"invalid consent scope: {label}")
    mode = value.get("mode")
    if mode == "enabled":
        epoch = value.get("consent_epoch")
        if not isinstance(epoch, str) or not CONSENT_EPOCH_PATTERN.fullmatch(epoch):
            raise ConsentError(f"invalid consent epoch: {label}")
    elif mode != "disabled":
        raise ConsentError(f"invalid consent mode: {label}")
    return dict(value)


def _load_cache(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"schema_version": SCHEMA_VERSION, "user": {}, "projects": {}}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConsentError(f"invalid consent cache: {path}") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != SCHEMA_VERSION
        or not isinstance(value.get("user"), dict)
        or not isinstance(value.get("projects"), dict)
        or _timestamp(value.get("updated_at")) is None
    ):
        raise ConsentError(f"invalid consent cache: {path}")
    projects: dict[str, dict[str, Any]] = {}
    for key, raw in value["projects"].items():
        if not isinstance(key, str) or not PROJECT_KEY_PATTERN.fullmatch(key):
            raise ConsentError(f"invalid consent project key: {key}")
        selected = _scope(raw, f"projects.{key}")
        if selected is None:
            raise ConsentError(f"empty consent project scope: {key}")
        projects[key] = selected
    return {
        "schema_version": SCHEMA_VERSION,
        "user": _scope(value["user"], "user") or {},
        "projects": projects,
    }


def _unsupported(platform: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "platform": platform,
        "effective_mode": "disabled",
        "effective_scope": "unsupported_host",
        "consent_epoch": None,
        "reason": "unsupported_host",
        "supported_hosts": list(supported_host_ids()),
    }


def _resolve(repo: Path, platform: str, path: Path, *, deadline: float | None = None) -> dict[str, Any]:
    _remaining(deadline)
    cache = _load_cache(path)
    options = {"deadline": deadline} if deadline is not None else {}
    fingerprint = project_fingerprint(repo, **options)
    _remaining(deadline)
    user = cache["user"] or None
    project = cache["projects"].get(fingerprint)
    if user and user.get("mode") == "disabled":
        selected, scope = user, "user"
    elif project:
        selected, scope = project, "project"
    elif user:
        selected, scope = user, "user"
    else:
        selected, scope = {"mode": "disabled"}, "default"
    enabled = selected.get("mode") == "enabled"
    return {
        "schema_version": SCHEMA_VERSION,
        "platform": platform,
        "cache_path": str(path),
        "project_fingerprint": fingerprint,
        "effective_mode": "enabled" if enabled else "disabled",
        "effective_scope": scope,
        "consent_epoch": selected.get("consent_epoch") if enabled else None,
        "reason": None if enabled else "telemetry_disabled",
    }


def resolve_for_platform(
    repo: Path,
    platform: str,
    cache_path: Path | None = None,
) -> dict[str, Any]:
    canonical = normalize_host_id(platform)
    adapter = get_host_adapter(canonical)
    if adapter is None:
        return _unsupported(canonical)
    root = _repo_root(repo)
    return _resolve(root, canonical, cache_path or adapter.consent_cache_path())


def _acquire_read_lock(fd: int, deadline: float | None) -> None:
    # Windows has no shared lock; preserve the bounded wait for ordinary
    # callers as well as the tighter budget supplied by optional Cursor hooks.
    windows_deadline = time.monotonic() + CACHE_LOCK_TIMEOUT_SECONDS if os.name == "nt" else None
    while True:
        _remaining(deadline)
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_SH | (fcntl.LOCK_NB if deadline is not None else 0))
            return
        except OSError as exc:
            if windows_deadline is not None:
                wait = windows_deadline - time.monotonic()
                if wait <= 0:
                    raise ConsentError("consent cache lock timed out") from exc
                if deadline is not None:
                    wait = min(wait, _remaining(deadline))
                time.sleep(min(0.01, wait))
                continue
            if deadline is None:
                raise
            time.sleep(min(0.01, _remaining(deadline)))


@contextmanager
def _cache_lock(path: Path, *, deadline: float | None = None) -> Iterator[None]:
    lock_path = path.with_suffix(f"{path.suffix}.lock")
    if os.name != "nt" and not lock_path.is_file():
        # Coordinate the first reader/writer race without requiring a write
        # inside a sandbox-owned host config directory.
        anchor_path = path.parent.parent.parent
        anchor_fd = os.open(anchor_path, os.O_RDONLY)
        try:
            _acquire_read_lock(anchor_fd, deadline)
            try:
                if lock_path.is_file():
                    with _cache_lock(path, deadline=deadline):
                        yield
                else:
                    yield
            finally:
                fcntl.flock(anchor_fd, fcntl.LOCK_UN)
        finally:
            os.close(anchor_fd)
        return

    if not lock_path.parent.exists():
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    read_existing = os.name != "nt"
    with lock_path.open("r" if read_existing else "a+") as handle:
        if os.name == "nt":
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write("0")
                handle.flush()
            handle.seek(0)
        _acquire_read_lock(handle.fileno(), deadline)
        try:
            yield
        finally:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def consent_snapshot(repo: Path, platform: str, *, deadline: float | None = None) -> Iterator[dict[str, Any]]:
    canonical = normalize_host_id(platform)
    adapter = get_host_adapter(canonical)
    if adapter is None:
        raise ConsentError(f"Lite telemetry host unsupported: {canonical}")
    options = {"deadline": deadline} if deadline is not None else {}
    root = _repo_root(repo, **options)
    path = adapter.consent_cache_path()
    with _cache_lock(path, **options):
        yield _resolve(root, canonical, path, **options)


@contextmanager
def consent_lease(
    repo: Path, platform: str, expected_consent_epoch: str
) -> Iterator[dict[str, Any]]:
    epoch = str(expected_consent_epoch or "").strip()
    if not CONSENT_EPOCH_PATTERN.fullmatch(epoch):
        raise ConsentLeaseUnavailable("valid Lite consent epoch is required")
    with consent_snapshot(repo, platform) as state:
        if state.get("effective_mode") != "enabled" or state.get("consent_epoch") != epoch:
            raise ConsentLeaseUnavailable("Lite consent epoch is no longer enabled")
        yield state
