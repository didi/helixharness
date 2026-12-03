"""Freeze resource trees without injecting their contents into the model prompt."""
from __future__ import annotations

import base64
import os
from pathlib import Path

from .contract import PluginError, relative, require

MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 512
EXCLUDED = {'.git', '.venv', 'venv', 'node_modules', '.secrets', '.ssh', '.helixharness', '.claude', '.codex', 'output', '__pycache__', '.DS_Store', '.env'}


def excluded(path):
    return any(part in EXCLUDED or part.startswith('.env.') or part.endswith('.pyc') for part in Path(path).parts)


def decode(content):
    if isinstance(content, str):
        return content.encode('utf-8')
    require(isinstance(content, dict) and set(content) == {'encoding', 'data'} and content['encoding'] == 'base64', 'invalid binary resource')
    try:
        return base64.b64decode(content['data'], validate=True)
    except (ValueError, TypeError) as exc:
        raise PluginError('invalid base64 resource') from exc


def validate_resource(resource):
    require(set(resource) <= {'entry', 'files', 'executables'} and {'entry', 'files'} <= set(resource), 'invalid resource fields')
    files = resource['files']
    require(isinstance(files, dict) and 0 < len(files) <= MAX_FILES, 'resource requires 1..512 files')
    require(resource['entry'] in files and isinstance(files[resource['entry']], str), 'entry must be a UTF-8 instruction file')
    total = 0
    for path, content in files.items():
        relative(path)
        require(not excluded(path), 'excluded resource path: ' + path)
        total += len(decode(content))
    require(total <= MAX_BYTES, 'source resource limit exceeded')
    modes = resource.get('executables', [])
    require(isinstance(modes, list) and all(isinstance(p, str) for p in modes) and len(set(modes)) == len(modes) and set(modes) <= set(files), 'invalid executable resource list')
    return resource


def snapshot(root, entry, names=None):
    from .storage import safe_path
    root = Path(root)
    if names is None:
        names = []
        for folder, directories, filenames in os.walk(root, followlinks=False):
            for name in list(directories):
                path = (Path(folder) / name).relative_to(root).as_posix()
                if excluded(path):
                    directories.remove(name)
                else:
                    safe_path(root, path)  # Reject external and internal symlinks explicitly.
            for name in filenames:
                path = (Path(folder) / name).relative_to(root).as_posix()
                if not excluded(path):
                    names.append(path)
    require(0 < len(names) <= MAX_FILES, 'resource requires 1..512 files')
    files, executables, total = {}, [], 0
    for name in sorted(names):
        require(not excluded(name), 'excluded resource path: ' + name)
        path = safe_path(root, name)
        require(path.is_file(), 'registered source is missing')
        require(path.stat().st_size <= MAX_BYTES - total, 'source resource limit exceeded')
        data = path.read_bytes()
        total += len(data)
        try:
            files[name] = data.decode('utf-8')
        except UnicodeDecodeError:
            files[name] = {'encoding': 'base64', 'data': base64.b64encode(data).decode('ascii')}
        if path.stat().st_mode & 0o111:
            executables.append(name)
    result = {'entry': entry, 'files': files}
    if executables:
        result['executables'] = executables
    return validate_resource(result)


def materialize(root, resource):
    from .storage import safe_path
    validate_resource(resource)
    for name, content in resource['files'].items():
        path = safe_path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(decode(content))
        path.chmod(0o700 if name in resource.get('executables', []) else 0o600)


def verify_materialized(root, resource):
    from .storage import safe_path
    for name, content in resource['files'].items():
        path = safe_path(root, name)
        require(path.is_file() and path.read_bytes() == decode(content), 'frozen resource changed: ' + name)
        if os.name == 'nt':
            continue  # Windows filesystems do not preserve POSIX execute bits.
        require(bool(path.stat().st_mode & 0o111) == (name in resource.get('executables', [])), 'frozen resource mode changed: ' + name)
