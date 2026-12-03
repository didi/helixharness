"""New-feature execution choices, separate from editable workflow definitions."""
from __future__ import annotations

from pathlib import Path

from .contract import require
from .scopes import global_root, inherits, is_global
from .storage import read_json, repository_binding_path, safe_path, write_json


def policy_path(repo):
    return repository_binding_path(repo).with_name('execution-policy.json')


def read_policy(repo):
    path = policy_path(repo)
    if not path.exists():
        return None
    value = read_json(path)
    require(isinstance(value, dict) and value.get('schema_version') == 1
            and value.get('mode') in {'native', 'global', 'workflow'}, '执行方式配置不可读取。')
    require(value['mode'] != 'global' or not is_global(repo), '全局默认不能继承自身。')
    if value['mode'] == 'workflow':
        require(isinstance(value.get('profile_id'), str) and value['profile_id'], '请选择指定工作流。')
    return value


def startup_policy(repo):
    """Resolve current execution policy without promoting old saved pointers."""
    policy = read_policy(repo)
    if policy is None and not is_global(repo) and inherits(repo) and read_policy(global_root()) is not None:
        return {'schema_version': 1, 'mode': 'global'}
    return policy


def policy_view(repo):
    from .editor_drafts import configuration_version
    from .profiles import view
    from .storage import read_binding
    library = view(repo)
    policy = read_policy(repo)
    if policy is None:
        mode = 'global' if not is_global(repo) and inherits(repo) else 'workflow' if read_binding(repo) else 'native'
        policy = {'mode': mode, 'profile_id': library['active_id']}
    return {'repo_root': str(Path(repo).resolve()), 'scope': 'global' if is_global(repo) else 'project',
            'mode': policy['mode'], 'profile_id': policy.get('profile_id'),
            'profiles': library['profiles'], 'state_revision': configuration_version(repo)}


def set_policy(repo, mode, profile_id, expected_version):
    """Only the next feature changes; saved schemes and existing snapshots are retained."""
    from .editor_drafts import configuration_version
    from .profiles import candidate, directory_record
    require(expected_version == configuration_version(repo), '配置已改变，请重新读取后保存。')
    require(mode in {'native', 'global', 'workflow'}, '请选择有效的执行方式。')
    require(mode != 'global' or not is_global(repo), '全局默认不能继承自身。')
    value = {'schema_version': 1, 'mode': mode}
    if mode == 'workflow':
        candidate(repo, profile_id)  # Validate the selected saved scheme before writing.
        value['profile_id'] = profile_id
    if not is_global(repo):
        write_json(*directory_record(repo))
    write_json(policy_path(repo), value)
    return policy_view(repo)


def native_path(repo, feature):
    return safe_path(repo, '.helixharness/workflow-plugins/features/' + feature + '/native.json')


def is_native_feature(repo, feature):
    path = native_path(repo, feature)
    if not path.exists():
        return False
    require(read_json(path) == {'schema_version': 1, 'mode': 'native', 'feature': feature},
            '原生流程启动记录不可读取，请恢复原记录。')
    return True


def freeze_policy(repo, feature, policy):
    """Called under the existing startup lock; never rewrite a frozen feature."""
    from .profiles import candidate
    from .storage import effective_cache, read_binding, validate_cache
    source = repo
    if policy['mode'] == 'global':
        source = global_root()
        policy = read_policy(source)
        if policy is None:
            require(read_binding(source) is None, '缺少当前执行方式配置，请在工作流页面重新保存。')
            policy = {'mode': 'native'}
    if policy['mode'] == 'native':
        write_json(native_path(repo, feature), {'schema_version': 1, 'mode': 'native', 'feature': feature})
        return None
    base, overlay, profile = candidate(source, policy['profile_id'])
    from .personal import read_overlay
    from .storage import PlatformUnavailable, base_cache, request, snapshot_base, sync, workflow_route
    if source != repo and inherits(repo):
        overlay = read_overlay(repo)
    startup = None
    if base['binding'].get('kind') not in {'official', 'catalog'}:
        try:
            if base['binding'] == read_binding(repo):
                sync(repo, refresh=True)
                base = base_cache(repo)
            else:
                # A selected saved scheme need not be the one open in the editor.
                # Refresh its remote revision without changing editable pointers.
                base = snapshot_base(repo, base['binding'],
                                     request(base['binding'], workflow_route(base['binding']) + '/bundle'))
            startup = {'status': 'synced', 'revision': base['bundle']['revision']}
        except PlatformUnavailable:
            startup = {'status': 'offline_cache', 'warning': '平台暂时不可达，本需求使用本地缓存；未确认是否存在更新。'}
    cache = effective_cache(repo, base, overlay)
    cache['execution_profile'] = {'id': profile['id'], 'name': profile['name']}
    if startup is not None:
        cache['startup_sync'] = startup
    validate_cache(cache)
    write_json(safe_path(repo, '.helixharness/workflow-plugins/features/' + feature + '/plan.json'), cache)
    return cache
