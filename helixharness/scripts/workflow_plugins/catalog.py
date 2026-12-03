"""Versioned official catalogs: bundled content plus optional platform downloads.

Only data and packaged Skill resources cross this boundary. The installed engine
continues to own the protected Lite lifecycle and its execution protocol.
"""
from __future__ import annotations

import copy
import os
import re
import urllib.parse
from pathlib import Path

from .contract import PluginError, digest, identifier, require

KINDS = ('plugins', 'workflows')
API_VERSION = 1
RUNTIME_API = 'lite-plugins-v1'
DEFAULTS_PATH = Path(__file__).resolve().parents[2] / 'reference/platform-defaults.json'


def origin(value):
    require(isinstance(value, str), '平台地址必须是字符串。')
    parsed = urllib.parse.urlparse(value)
    require(parsed.scheme == 'https'
            or (parsed.scheme == 'http' and parsed.hostname in {'localhost', '127.0.0.1', '::1'}),
            '平台地址需要 HTTPS；仅本机可使用 HTTP。')
    require(parsed.netloc and not parsed.username and not parsed.password and not parsed.query
            and not parsed.fragment and parsed.path in {'', '/'}, '平台地址只填写 origin，不包含路径或凭据。')
    return value.rstrip('/')


def cache_root():
    from .scopes import global_root
    from .storage import safe_path
    return safe_path(global_root(), 'catalog')


def settings():
    from .storage import read_json
    path = cache_root() / 'settings.json'
    if 'HELIXHARNESS_PLATFORM_URL' in os.environ:
        endpoint = os.environ['HELIXHARNESS_PLATFORM_URL']
    else:
        value = read_json(path) if path.exists() else read_json(DEFAULTS_PATH) if DEFAULTS_PATH.exists() else {}
        endpoint = value.get('endpoint', '')
    return {'endpoint': origin(endpoint) if endpoint else ''}


def configure(endpoint):
    from .storage import write_json
    value = {'endpoint': origin(endpoint) if endpoint else ''}
    write_json(cache_root() / 'settings.json', value)
    return value


def _plugin_source(plugin):
    from .recommendations import official_templates
    require(isinstance(plugin, dict), 'invalid catalog plugin')
    source = plugin.get('source', {})
    require(isinstance(source, dict), 'invalid catalog plugin source')
    require(source.get('kind') == 'package', '平台插件必须自带 package 资源，不能指定本机路径。')


def validate_entry(kind, entry):
    """Validate before persisting or exposing executable content to a draft."""
    from .personal import empty_overlay, merge
    from .recommendations import official_base
    require(kind in KINDS, 'invalid catalog kind')
    fields = {'id', 'version', 'name', 'description', 'runtime_api', 'digest', 'content'}
    require(isinstance(entry, dict) and set(entry) == fields, 'invalid catalog entry fields')
    identifier(entry['id'])
    require(len(entry['id']) <= 96, 'catalog id is too long')
    require(all(isinstance(entry[k], str) and entry[k].strip() for k in ('version', 'name', 'description')),
            'catalog identity is missing')
    require(entry['runtime_api'] == RUNTIME_API, '目录内容要求不兼容的执行协议，请升级客户端后再使用。')
    require(entry['digest'] == digest({k: v for k, v in entry.items() if k != 'digest'}), 'catalog digest mismatch')
    binding = {'kind': 'official', 'template_id': 'basic', 'project_id': 'official-basic'}
    overlay = empty_overlay()
    content = entry['content']
    if kind == 'plugins':
        _plugin_source(content)
        require(content.get('id') == entry['id'] and content.get('version') == entry['version'], 'catalog plugin identity mismatch')
        overlay['plugins'] = [content]
        # A standalone plugin has no chosen workflow yet. Validate its declared
        # independent positions in a temporary overlay, never in fixed core slots.
        require(isinstance(content.get('slots'), list) and bool(content['slots'])
                and all(isinstance(slot, str) and slot.startswith('custom.') for slot in content['slots']),
                '固定挂载入口已移除；平台插件须声明独立阶段。')
        overlay['stages'] = [{'id': slot, 'name': slot, 'after': 'propose'} for slot in content['slots']]
    else:
        require(isinstance(content, dict) and set(content) == {'plugins', 'bindings', 'stages'}, 'invalid catalog workflow fields')
        require(all(isinstance(content[k], list) for k in content), 'invalid catalog workflow collections')
        for plugin in content['plugins']:
            _plugin_source(plugin)
        overlay.update(copy.deepcopy(content))
        for step in overlay['bindings']:
            require(isinstance(step, dict) and step.get('scope') == 'personal', 'catalog templates require personal scope')
    for plugin in overlay['plugins']:
        for field in ('inputs', 'outputs', 'parameters'):
            schema = plugin.get(field, {})
            require(isinstance(schema, dict) and isinstance(schema.get('properties'), dict)
                    and isinstance(schema.get('required'), list), 'catalog schemas require properties and required')
    merge(official_base(binding), overlay)
    return entry


def fetch(endpoint, kind):
    from .storage import request
    require(kind in KINDS, 'invalid catalog kind')
    value = request({'endpoint': origin(endpoint)}, 'catalog/v1/' + kind, timeout=8)
    require(isinstance(value, dict) and set(value) == {'schema_version', 'items'}
            and type(value['schema_version']) is int and value['schema_version'] == API_VERSION,
            'unsupported catalog response version')
    require(isinstance(value['items'], list) and len(value['items']) <= 200, 'invalid catalog items')
    items = [validate_entry(kind, item) for item in value['items']]
    require(len({(item['id'], item['version']) for item in items}) == len(items), 'duplicate catalog version')
    return items


def discover(endpoint):
    """Optional and explicit: a missing platform never hides bundled choices."""
    result = {'plugins': [], 'workflows': [], 'errors': [], 'configured': bool(endpoint)}
    if not endpoint:
        return result
    endpoint = origin(endpoint)
    for kind in KINDS:
        try:
            result[kind] = fetch(endpoint, kind)
        except (PluginError, OSError, KeyError, TypeError) as exc:
            result['errors'].append({'kind': kind, 'message': str(exc)})
    return result


def _index():
    from .storage import read_json
    path = cache_root() / 'index.json'
    value = read_json(path) if path.exists() else {kind: {} for kind in KINDS}
    require(isinstance(value, dict) and set(value) == set(KINDS)
            and all(isinstance(value[k], dict) for k in KINDS), 'invalid catalog index')
    return value


def cached(kind, sha):
    from .storage import read_json, safe_path
    require(kind in KINDS and isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha), 'invalid catalog cache key')
    record = read_json(safe_path(cache_root(), kind + '/' + sha + '.json'))
    require(isinstance(record, dict) and set(record) == {'endpoint', 'entry'}, 'invalid catalog cache record')
    origin(record['endpoint'])
    validate_entry(kind, record['entry'])
    require(record['entry']['digest'] == sha, 'catalog cache digest mismatch')
    return record


def installed():
    from .installations import inspect_entry
    result = {kind: [] for kind in KINDS}
    for kind, records in _index().items():
        for key, sha in records.items():
            record = cached(kind, sha)
            require(key == digest([record['endpoint'], record['entry']['id'], record['entry']['version']]), 'catalog index identity mismatch')
            record['installations'] = inspect_entry(kind, record['entry'])
            result[kind].append(record)
    return result


def local_state():
    current_settings = {'endpoint': ''}
    try:
        current_settings = settings()
        return {'settings': current_settings, 'installed': installed()}
    except (PluginError, OSError, KeyError, TypeError) as exc:
        return {'settings': current_settings, 'installed': {'plugins': [], 'workflows': []}, 'error': str(exc)}


def download(endpoint, kind, item_id, version, expected_digest):
    """Install the selected revision, retaining previous pinned resources."""
    from .installations import install_entry
    from .storage import read_json, safe_path, write_json
    endpoint = origin(endpoint)
    entry = next((item for item in fetch(endpoint, kind) if item['id'] == item_id and item['version'] == version), None)
    require(entry is not None, '平台已移除该版本，请刷新目录。')
    require(entry['digest'] == expected_digest, '平台内容已改变，请刷新并重新选择。')
    records = _index()
    key = digest([endpoint, item_id, version])
    previous = records[kind].get(key)
    installations = install_entry(kind, entry, repair=True)
    path = safe_path(cache_root(), kind + '/' + entry['digest'] + '.json')
    record = {'endpoint': endpoint, 'entry': entry}
    if path.exists():
        existing = read_json(path)
        require(existing.get('entry') == entry, 'cached catalog content changed')
        # Identical content can be mirrored; preserve the original source record.
        endpoint = existing['endpoint']
        key = digest([endpoint, item_id, version])
    else:
        write_json(path, record)
    records[kind][key] = entry['digest']
    write_json(cache_root() / 'index.json', records)
    return {'downloaded': True, 'updated': previous is not None and previous != entry['digest'],
            'kind': kind, 'id': item_id, 'version': version, 'digest': entry['digest'], 'installations': installations}


def ensure_available(endpoint, kind, item_id, version, expected_digest):
    """Use a verified local release offline, or fetch exactly the selected release."""
    from .storage import safe_path
    endpoint = origin(endpoint)
    require(kind in KINDS, 'invalid catalog kind')
    key = digest([endpoint, item_id, version])
    previous = _index()[kind].get(key)
    if previous == expected_digest:
        if not safe_path(cache_root(), kind + '/' + previous + '.json').exists():
            return download(endpoint, kind, item_id, version, expected_digest)
        record = cached(kind, previous)
        require((record['entry']['id'], record['entry']['version']) == (item_id, version), 'catalog cache identity mismatch')
        from .installations import install_entry
        installations = install_entry(kind, record['entry'], repair=True)
        return {'downloaded': False, 'updated': False, 'kind': kind, 'id': item_id, 'version': version,
                'digest': previous, 'installations': installations}
    return download(endpoint, kind, item_id, version, expected_digest)


def use_workflow(repo, sha, expected_version):
    """Activate a complete pinned template only after resources and bindings validate."""
    from .editor_drafts import configuration_version, save_configuration
    from .profiles import new_metadata, view

    require(expected_version == configuration_version(repo), '配置已在其他页面改变，请刷新后再应用。')
    entry = cached('workflows', sha)['entry']
    base, overlay = workflow_candidate(repo, sha)
    names = {p['name'] for p in view(repo)['profiles']}
    name, index = entry['name'], 2
    while name in names:
        name, index = f"{entry['name']} {index}", index + 1
    save_configuration(repo, base, overlay, profile=new_metadata(name, entry['description']))


def presentation(endpoint):
    """Fetch whitelisted display text; never interpret remotely supplied markup."""
    from .storage import request
    value = request({'endpoint': origin(endpoint)}, 'catalog/v1/presentation', timeout=8)
    keys = {'schema_version', 'notice', 'workflow_heading', 'workflow_description', 'plugin_heading', 'plugin_description'}
    require(isinstance(value, dict) and set(value) <= keys and type(value.get('schema_version')) is int
            and value['schema_version'] == 1, 'unsupported presentation schema')
    require(all(isinstance(v, str) and len(v) <= 2000 for k, v in value.items() if k != 'schema_version'),
            '页面展示内容必须是纯文本。')
    return value


def workflow_base(binding):
    from .recommendations import official_base
    entry = cached('workflows', binding['catalog_digest'])['entry']
    require(binding == workflow_binding(entry), 'catalog workflow binding mismatch')
    base = official_base({'kind': 'official', 'template_id': 'basic', 'project_id': 'official-basic'})
    base['project_id'] = binding['project_id']
    base['digest'] = digest({k: v for k, v in base.items() if k != 'digest'})
    return base


def workflow_binding(entry):
    return {'kind': 'catalog', 'template_id': entry['id'], 'version': entry['version'],
            'catalog_digest': entry['digest'], 'project_id': 'catalog-' + entry['id']}


def workflow_candidate(repo, sha):
    from .personal import empty_overlay
    from .storage import effective_cache, snapshot_base
    entry = cached('workflows', sha)['entry']
    binding = workflow_binding(entry)
    base = snapshot_base(repo, binding, workflow_base(binding))
    from .installations import inspect_entry
    overlay = {**empty_overlay(), **copy.deepcopy(entry['content'])}
    overlay['plugins'] = [item['plugin'] for item in inspect_entry('workflows', entry)]
    effective_cache(repo, base, overlay)
    return base, overlay
