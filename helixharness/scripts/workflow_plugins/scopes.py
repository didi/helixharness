"""User defaults and field-level repository differences; execution stays repo-local."""
from __future__ import annotations

import copy
from contextvars import ContextVar
import os
from pathlib import Path

from .contract import PluginError, require


editor_home = ContextVar("helixharness_editor_home", default=None)


def user_directory(override, relative):
    configured = os.environ.get(override)
    if configured:
        return Path(configured).expanduser().resolve()
    try:
        home = Path.home()
    except RuntimeError as exc:
        # Windows hosts can start a child with neither USERPROFILE nor HOMEDRIVE.
        # Read the same account profile through the shell in that environment.
        if os.name != 'nt':
            raise PluginError(f'Cannot locate the user directory. Set {override}.') from exc
        import ctypes
        profile = ctypes.create_unicode_buffer(260)
        csidl_profile = 0x0028
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl_profile, None, 0, profile) != 0 or not profile.value:
            raise PluginError(f'Cannot locate the Windows profile. Set {override}.') from exc
        home = Path(profile.value)
    return (home / relative).resolve()


def global_root():
    """Keep personal settings outside business repositories and plugin installations."""
    if editor_home.get() is not None:
        return editor_home.get()
    return user_directory('HELIXHARNESS_WORKFLOW_HOME', '.config/helixharness/workflows')


def is_global(repo):
    return Path(repo).resolve() == global_root()


def project_path(repo):
    from .storage import repository_binding_path
    return repository_binding_path(repo).with_name('project-overrides.json')


def inherits(repo):
    from .personal import overlay_path
    from .storage import local_binding
    if is_global(repo):
        return False
    if project_path(repo).exists():
        return True
    # Existing configurations remain independent until explicitly restored to inheritance.
    return local_binding(repo) is None and not overlay_path(repo).exists()


def difference(before, after):
    """Represent changed fields only, including explicit deletion and list ordering."""
    if before == after:
        return {}
    if isinstance(before, dict) and isinstance(after, dict):
        return {'kind': 'map', 'removed': sorted(before.keys() - after.keys()),
                'changes': {key: ({'kind': 'add', 'value': copy.deepcopy(value)} if key not in before
                                  else difference(before[key], value))
                            for key, value in after.items() if key not in before or before[key] != value}}
    if (isinstance(before, list) and isinstance(after, list)
            and all(isinstance(v, dict) and isinstance(v.get('id'), str) for v in before + after)):
        require(len({v['id'] for v in before}) == len(before) and len({v['id'] for v in after}) == len(after),
                'duplicate inherited configuration id')
        patch = difference({v['id']: v for v in before}, {v['id']: v for v in after})
        patch = {**patch, 'kind': 'records'}
        old_ids = {v['id'] for v in before}
        old_order = ([v['id'] for v in before if v['id'] in {r['id'] for r in after}]
                     + [v['id'] for v in after if v['id'] not in old_ids])
        new_order = [v['id'] for v in after]
        if old_order != new_order:
            patch['order'] = [v['id'] for v in after]
        return patch
    return {'kind': 'set', 'value': copy.deepcopy(after)}


def apply_difference(base, patch):
    require(isinstance(patch, dict), 'invalid project difference')
    if not patch:
        return copy.deepcopy(base)
    kind = patch.get('kind')
    if kind in {'set', 'add'}:
        require(set(patch) == {'kind', 'value'}, 'invalid project value override')
        return copy.deepcopy(patch['value'])
    require(kind in {'records', 'map'} and set(patch) <= {'kind', 'changes', 'removed', 'order'},
            'invalid project difference fields')
    require(isinstance(patch.get('changes', {}), dict)
            and isinstance(patch.get('removed', []), list)
            and all(isinstance(key, str) for key in patch.get('removed', [])), 'invalid project difference collections')
    if kind == 'records':
        require(isinstance(base, list), '全局列表类型已改变，请恢复继承后重新配置。')
        records = apply_difference({v['id']: v for v in base}, {**patch, 'kind': 'map'})
        order = patch.get('order', [])
        require(isinstance(order, list) and all(isinstance(key, str) for key in order), 'invalid project order')
        return [records[key] for key in dict.fromkeys(order + list(records)) if key in records]
    require(kind == 'map' and isinstance(base, dict), '全局字段类型已改变，请恢复继承后重新配置。')
    result = copy.deepcopy(base)
    for key in patch.get('removed', []):
        result.pop(key, None)
    for key, change in patch.get('changes', {}).items():
        require(isinstance(change, dict), 'invalid project field override')
        if change.get('kind') == 'add':
            require('value' in change, 'missing project addition')
            require(key not in result or result[key] == change['value'],
                    f'全局新增了与项目冲突的字段或标识 {key}，请恢复继承后重新配置。')
        else:
            require(key in result, f'全局已移除项目覆盖的字段或标识 {key}，请恢复继承后重新配置。')
        result[key] = apply_difference(result.get(key), change)
    return result


def inherited_overlay(repo):
    from .personal import read_overlay
    from .storage import read_binding, read_json
    overlay = read_overlay(global_root())
    path = project_path(repo)
    if path.exists():
        saved = read_json(path)
        require(isinstance(saved, dict) and saved.get('schema_version') == 1 and 'difference' in saved,
                'invalid project override version')
        require(saved.get('base_binding') == read_binding(global_root()),
                '全局流程来源已改变，请恢复继承并检查项目差异。')
        overlay = apply_difference(overlay, saved['difference'])
    return overlay


def metadata(repo):
    from .storage import read_binding
    global_scope = is_global(repo)
    return {'scope': 'global' if global_scope else 'project',
            'inherits_global': inherits(repo),
            'global_available': read_binding(global_root()) is not None,
            'config_location': str(global_root() if global_scope else project_path(repo).parent)}
