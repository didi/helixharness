"""Materialized, revision-pinned plugin installations shared by local workflows."""
from __future__ import annotations

import base64
import copy
from workflow_plugins.file_lock import acquire
import re
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote

from .contract import PluginError, digest, identifier, require


def validate_reference(source):
    require(set(source) == {'kind', 'plugin_id', 'version', 'ref'} and source['kind'] == 'installed',
            'invalid installed plugin reference')
    identifier(source['plugin_id'])
    require(isinstance(source['version'], str) and 0 < len(source['version']) <= 128, 'invalid installed version')
    require(isinstance(source['ref'], str) and re.fullmatch(r'[0-9a-f]{64}', source['ref']), 'invalid installed digest')


def revision_root(source):
    from .scopes import global_root
    from .storage import safe_path
    validate_reference(source)
    return safe_path(global_root(), '/'.join(('plugins', source['plugin_id'], quote(source['version'], safe=''), source['ref'])))


def source_snapshot(source):
    """Read installed files and fail closed if the pinned revision changed."""
    from .resources import snapshot
    from .storage import read_json, safe_path
    root = revision_root(source)
    manifest = read_json(safe_path(root, 'installation.json'))
    require(manifest['source'] == source, 'installed plugin identity mismatch')
    resource = snapshot(safe_path(root, 'resources'), manifest['entry'], manifest['paths'])
    if 'executables' in manifest:
        require(set(resource.get('executables', [])) == set(manifest['executables']), 'installed executable modes changed')
        resource['executables'] = manifest['executables']
    for name in manifest.get('binary_paths', []):
        if isinstance(resource['files'][name], str):
            resource['files'][name] = {'encoding': 'base64', 'data': base64.b64encode(resource['files'][name].encode()).decode('ascii')}
    require(digest(resource) == source['ref'], '已安装插件文件已改变，请重新下载安装。')
    return resource


def install(plugin, *, repair=False):
    """Install a package atomically; keep previous revisions for pinned workflows."""
    from .resources import materialize, validate_resource, verify_materialized
    from .storage import safe_path, write_json
    descriptor = copy.deepcopy(plugin)
    source = plugin['source']
    require(source['kind'] == 'package', 'only packaged plugins can be installed')
    resource = validate_resource({k: source[k] for k in ('entry', 'files', 'executables') if k in source})
    require(source['ref'] == digest(resource), 'package digest mismatch')
    reference = {'kind': 'installed', 'plugin_id': plugin['id'], 'version': plugin['version'], 'ref': source['ref']}
    descriptor['source'] = reference
    root = revision_root(reference)
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    repaired = False
    with safe_path(root.parent, 'install.lock').open('a') as lock:
        acquire(lock)
        valid = False
        if root.exists():
            try:
                source_snapshot(reference)
                valid = True
            except (PluginError, OSError, KeyError, TypeError):
                require(repair, '已安装插件文件缺失或已改变，请点击重新下载。')
                repaired = True
        if not valid:
            pending = Path(tempfile.mkdtemp(prefix='.install-', dir=root.parent))
            try:
                materialize(pending / 'resources', resource)
                verify_materialized(pending / 'resources', resource)
                manifest = {'source': reference, 'entry': resource['entry'], 'paths': sorted(resource['files']),
                            'binary_paths': [name for name, body in resource['files'].items() if isinstance(body, dict)]}
                if 'executables' in resource:
                    manifest['executables'] = resource['executables']
                write_json(pending / 'installation.json', manifest)
                if root.exists():
                    # Preserve unexpected user changes as well as healthy old revisions.
                    backup = Path(tempfile.mkdtemp(prefix='.replaced-', dir=root.parent))
                    backup.rmdir()
                    root.rename(backup)
                pending.rename(root)
            finally:
                if pending.exists():
                    shutil.rmtree(pending)
    return {'plugin': descriptor, 'id': plugin['id'], 'version': plugin['version'], 'digest': source['ref'],
            'directory': str(root / 'resources'), 'status': 'installed', 'repaired': repaired}


def install_entry(kind, entry, *, repair=False):
    plugins = [entry['content']] if kind == 'plugins' else entry['content']['plugins']
    return [install(plugin, repair=repair) for plugin in plugins]


def inspect_entry(kind, entry):
    """Read existing installations without upgrading old JSON-only caches."""
    plugins = [entry['content']] if kind == 'plugins' else entry['content']['plugins']
    results = []
    for plugin in plugins:
        if plugin['source']['kind'] == 'builtin':
            results.append(install(plugin))
            continue
        source = {'kind': 'installed', 'plugin_id': plugin['id'], 'version': plugin['version'],
                  'ref': plugin['source']['ref']}
        require((revision_root(source) / 'installation.json').is_file(),
                '插件尚未安装；不支持旧的仅 JSON 缓存，请明确重新下载。')
        source_snapshot(source)
        descriptor = copy.deepcopy(plugin)
        descriptor['source'] = source
        results.append({'plugin': descriptor, 'id': plugin['id'], 'version': plugin['version'],
                        'digest': source['ref'], 'directory': str(revision_root(source) / 'resources'),
                        'status': 'installed', 'repaired': False})
    return results
