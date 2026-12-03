"""Named local workflow snapshots; selecting a draft never changes the active workflow."""
from __future__ import annotations

import copy
import secrets
import subprocess
from pathlib import Path

from .contract import PluginError, digest, identifier, require
from .storage import base_cache, read_binding, read_json, repository_binding_path


def creation_target(repo, target):
    """Resolve an explicit creation scope without changing any saved configuration."""
    from .scopes import global_root
    if target is None:
        return Path(repo)
    require(isinstance(target, dict) and target.get('scope') in {'global', 'project'}, '请选择工作流适用范围。')
    if target['scope'] == 'global':
        return global_root()
    value = target.get('repo_root')
    require(isinstance(value, str) and value.strip(), '请选择 Git 仓库目录。')
    path = Path(value).expanduser()
    require(path.is_absolute() and path.is_dir(), '仓库目录必须是存在的绝对路径。')
    result = subprocess.run(['git', '-C', str(path), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
    require(result.returncode == 0, '所选目录不属于 Git 工作区，请选择仓库或其中的子目录。')
    return Path(result.stdout.strip()).resolve()


def library_path(repo):
    return repository_binding_path(repo).with_name('workflow-library.json')


def directory_record(repo):
    """Remember a configured repository for the workflow list, not for execution routing."""
    from .scopes import global_root
    identity = str(repository_binding_path(repo).resolve())
    path = global_root() / 'projects' / (digest(identity) + '.json')
    roots = read_json(path).get('repo_roots', []) if path.exists() else []
    value = {'repo_roots': list(dict.fromkeys([str(Path(repo).resolve()), *roots]))}
    return path, value


def directory(repo):
    """List saved workflow metadata across known scopes; never scan project contents."""
    from .scopes import global_root, is_global
    from .storage import local_binding
    roots = [global_root(), Path(repo).resolve()]
    # Opening an existing project registers it even when its workflow was saved
    # under a different configuration home (for example an isolated trial).
    from .local_config import recent_projects
    roots.extend(Path(p) for p in recent_projects() if Path(p).is_dir())
    warnings = []
    for path in sorted((global_root() / 'projects').glob('*.json')):
        try:
            candidates = read_json(path)['repo_roots']
            require(isinstance(candidates, list) and all(isinstance(p, str) for p in candidates),
                    'invalid workflow directory record')
            root = next((Path(p) for p in candidates if Path(p).is_dir()), None)
            if root is not None:
                roots.append(root)
            else:
                warnings.append('已保存工作流的目录当前不可用：' + '、'.join(candidates))
        except (PluginError, OSError, ValueError, KeyError, TypeError):
            warnings.append('有一条目录索引无法读取，其他工作流仍可使用。')
    from .editor_drafts import configuration_version
    from .execution_policy import read_policy
    profiles, scopes, seen = [], [], set()
    for root in roots:
        try:
            identity = str(repository_binding_path(root).resolve())
            if identity in seen:
                continue
            seen.add(identity)
            scopes.append({'repo_root': str(root), 'scope': 'global' if is_global(root) else 'project'})
            if not read_library(root)['profiles'] and local_binding(root) is None:
                continue
            library = view(root)
            policy = read_policy(root)
            active = policy.get('profile_id') if policy else library['active_id']
            revision = configuration_version(root)
            profiles.extend({**p, 'repo_root': str(root), 'scope': 'global' if is_global(root) else 'project',
                             'active': p['id'] == active, 'state_revision': revision} for p in library['profiles'])
        except (PluginError, OSError, ValueError):
            warnings.append('此目录的工作流暂不可读取：' + str(root))
    return {'profiles': profiles, 'scopes': scopes, 'warnings': warnings}


def read_library(repo):
    path = library_path(repo)
    if not path.exists():
        return {'schema_version': 1, 'active_id': None, 'profiles': []}
    value = read_json(path)
    require(isinstance(value, dict) and set(value) == {'schema_version', 'active_id', 'profiles'}
            and value['schema_version'] == 1 and isinstance(value['profiles'], list), '个人工作流列表格式无效。')
    ids = set()
    for item in value['profiles']:
        metadata(item)
        require(item['id'] not in ids and isinstance(item.get('base'), dict)
                and isinstance(item.get('overlay'), dict), '个人工作流记录无效。')
        ids.add(item['id'])
    require(value['active_id'] is None or value['active_id'] in ids, '当前个人工作流标识无效。')
    return value


def metadata(value):
    require(isinstance(value, dict), '个人工作流信息无效。')
    identifier(value.get('id'))
    require(isinstance(value.get('name'), str) and 0 < len(value['name'].strip()) <= 80, '请填写 1–80 字的工作流名称。')
    require(isinstance(value.get('description', ''), str) and len(value.get('description', '')) <= 500,
            '工作流介绍不能超过 500 字。')
    return {'id': value['id'], 'name': value['name'].strip(), 'description': value.get('description', '').strip()}


def new_metadata(name, description=''):
    return metadata({'id': 'workflow-' + secrets.token_hex(8), 'name': name, 'description': description})


def view(repo):
    library = read_library(repo)
    return {'profiles': [metadata(item) for item in library['profiles']], 'active_id': library['active_id']}


def candidate(repo, profile_id):
    from .personal import read_overlay
    library = read_library(repo)
    if profile_id is not None and profile_id == library['active_id']:
        require(read_binding(repo) is not None, '尚无当前工作流。')
        info = next(metadata(p) for p in library['profiles'] if p['id'] == profile_id)
        return base_cache(repo), read_overlay(repo), info
    record = next((p for p in library['profiles'] if p['id'] == profile_id), None)
    require(record is not None, '个人工作流不存在，请刷新后重试。')
    return copy.deepcopy(record['base']), copy.deepcopy(record['overlay']), metadata(record)


def configuration_preview(repo, profile_id):
    """Read a saved configuration without selecting a draft or executing a Skill."""
    from .personal import merge
    from .scopes import is_global
    from .skill_metadata import described_registrations
    base, overlay, profile = candidate(repo, profile_id)
    bundle, _ = merge(base['bundle'], overlay)
    return {'profile': profile, 'scope': 'global' if is_global(repo) else 'project',
            'repo_root': str(Path(repo).resolve()),
            'workflow': {'steps': bundle['workflow']['steps']},
            'plugins': bundle['plugins'], 'bindings': bundle['bindings'],
            'registrations': described_registrations(repo)}


def saved_library(repo, base, overlay, selected=None):
    """Return the next library value for the same rollback transaction as active settings."""
    from .personal import read_overlay
    library = copy.deepcopy(read_library(repo))
    active = next((p for p in library['profiles'] if p['id'] == library['active_id']), None)
    if read_binding(repo) is not None:
        try:
            old_base, old_overlay = base_cache(repo), read_overlay(repo)
        except (PluginError, OSError):
            old_base, old_overlay = None, None
        if active is not None and old_base is not None:
            active.update(base=old_base, overlay=old_overlay)
    info = metadata(selected) if selected is not None else metadata(active) if active else new_metadata('我的工作流')
    record = {**info, 'base': copy.deepcopy(base), 'overlay': copy.deepcopy(overlay)}
    library['profiles'] = [p for p in library['profiles'] if p['id'] != info['id']] + [record]
    library['active_id'] = info['id']
    return library


def delete_profile(repo, profile_id: str, expected_version: str, replacement_id: str | None = None) -> None:
    """Delete a saved scheme without requiring a replacement or changing frozen runs."""
    from .editor_drafts import configuration_version, save_configuration
    from .execution_policy import policy_path, read_policy
    from .personal import overlay_path
    from .scopes import is_global, project_path
    from .storage import private_root, write_json

    require(expected_version == configuration_version(repo), '配置已在其他页面改变，请刷新后再删除。')
    library = copy.deepcopy(read_library(repo))
    current = view(repo)
    require(any(item['id'] == profile_id for item in current['profiles']), '工作流不存在，请刷新后重试。')
    active_id = current['active_id']
    policy = read_policy(repo)
    require(replacement_id is None, '删除工作流不再接受 replacement_id；请在页面单独选择执行方式。')
    values = []
    enabled_id = policy.get('profile_id') if policy else active_id
    if enabled_id == profile_id:
        values.append((policy_path(repo), {'schema_version': 1, 'mode': 'native'}))
    library['profiles'] = [item for item in library['profiles'] if item['id'] != profile_id]
    if profile_id == active_id:
        library['active_id'] = None
        # Only remove editable pointers. Cached resources, receipts and feature snapshots remain.
        values.extend((path, None) for path in
                      (repository_binding_path(repo), overlay_path(repo), private_root(repo) / 'adopted.json'))
        if not is_global(repo):
            values.append((project_path(repo), None))
    values.append((library_path(repo), library))
    previous = [(path, read_json(path) if path.exists() else None) for path, _ in values]
    try:
        for path, value in values:
            if value is None:
                path.unlink(missing_ok=True)
            else:
                write_json(path, value)
    except (OSError, ValueError):
        for path, value in previous:
            if value is None:
                path.unlink(missing_ok=True)
            else:
                write_json(path, value)
        raise


def apply_template(repo, template_id: str, parameters: dict | None, expected_version: str) -> None:
    """Copy an official template and activate it in the existing rollback transaction."""
    from .editor_drafts import configuration_version, save_configuration
    from .recommendations import official_templates, template_candidate

    require(expected_version == configuration_version(repo), '配置已在其他页面改变，请刷新后再应用。')
    base, overlay = template_candidate(repo, template_id, parameters, replace_personal=True)
    template = next(t for t in official_templates() if t['id'] == template_id)
    name = template['name']
    existing = {item['name'] for item in view(repo)['profiles']}
    unique, index = name, 2
    while unique in existing:
        unique, index = f'{name} {index}', index + 1
    save_configuration(repo, base, overlay, profile=new_metadata(unique, template['description']))
