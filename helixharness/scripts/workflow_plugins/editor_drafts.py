"""Editor selections stay in server memory until the user explicitly saves."""
from __future__ import annotations

import copy
import secrets
from pathlib import Path

from .contract import digest, require
from .personal import binding_fingerprint, merge, overlay_path, read_overlay, validate_independent_additions
from .skill_metadata import described_registrations as registrations
from .storage import (
    base_cache,
    effective_cache,
    private_root,
    read_binding,
    read_json,
    repository_binding_path,
    resolve_binding,
    snapshot_base,
    workflow_route,
    write_json,
)


def configuration_version(repo):
    from .profiles import read_library
    from .scopes import global_root, is_global, project_path
    adopted = private_root(repo) / 'adopted.json'
    personal = overlay_path(repo)
    project = None if is_global(repo) else project_path(repo)
    from .execution_policy import read_policy
    return digest({'scope': str(repository_binding_path(repo)),
                   'global': {'binding': read_binding(global_root()), 'overlay': read_overlay(global_root())}
                   if not is_global(repo) else None,
                   'binding': read_binding(repo), 'overlay': read_json(personal) if personal.exists() else None,
                   'project': read_json(project) if project and project.exists() else None,
                   'adopted': read_json(adopted) if adopted.exists() else None,
                   'workflow_library': read_library(repo), 'execution_policy': read_policy(repo),
                   'global_execution_policy': read_policy(global_root()) if not is_global(repo) else None})


def workflow_candidate(repo, body):
    from .storage import request
    binding = resolve_binding(repo, body['endpoint'], team_id=body['team_id'], workflow_id=body['workflow_id'])
    return snapshot_base(repo, binding, request(binding, workflow_route(binding) + '/bundle'))


def save_configuration(repo, base, overlay, *, inherit_global=False, profile=None, remove_profile_id=None,
                       independent=False):
    """Validate first; roll back active settings if any write fails."""
    overlay = copy.deepcopy(overlay)
    merge(base['bundle'], overlay)
    overlay['base_bindings'] = {bid: binding_fingerprint(base['bundle'], bid) for bid in overlay['overrides']}
    effective = effective_cache(repo, base, overlay)
    validate_independent_additions(effective['bundle'], overlay)
    from .profiles import library_path, saved_library
    library = saved_library(repo, base, overlay, profile)
    if remove_profile_id is not None:
        require(remove_profile_id != library['active_id'], '不能删除替代工作流。')
        library['profiles'] = [item for item in library['profiles'] if item['id'] != remove_profile_id]
    root = private_root(repo, True)
    write_json(root / 'base-cache' / (base['bundle']['digest'] + '.json'), base)
    write_json(root / 'cache' / (effective['bundle']['digest'] + '.json'), effective)
    from .scopes import difference, global_root, inherits, is_global, project_path
    use_global = (not independent and not is_global(repo) and (inherits(repo) or inherit_global)
                  and base['binding'] == read_binding(global_root()))
    if use_global:
        values = [(project_path(repo), {'schema_version': 1, 'base_binding': base['binding'],
                                       'difference': difference(read_overlay(global_root()), overlay)}),
                  (overlay_path(repo), None), (repository_binding_path(repo), None)]
    else:
        values = [(overlay_path(repo), overlay), (repository_binding_path(repo), base['binding'])]
        if not is_global(repo):
            values.append((project_path(repo), None))
    values.append((root / 'adopted.json', {'digest': effective['bundle']['digest']}))
    values.append((library_path(repo), library))
    from .execution_policy import policy_path
    values.append((policy_path(repo), {'schema_version': 1, 'mode': 'global'} if inherit_global
                   else {'schema_version': 1, 'mode': 'workflow', 'profile_id': library['active_id']}))
    if not is_global(repo):
        from .profiles import directory_record
        values.append(directory_record(repo))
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

    if not is_global(repo):
        from .execution_projects import register_execution_project
        register_execution_project(repo)


class EditorDrafts:
    def __init__(self, repo):
        self.repo = Path(repo)
        self.choices = {}

    def select(self, base, overlay, expected_version, *, inherit_global=False, profile=None, independent=False):
        require(expected_version == configuration_version(self.repo), '配置已在其他页面改变，请刷新后重新选择。')
        effective = effective_cache(self.repo, base, overlay)
        key = secrets.token_urlsafe(24)
        self.choices[key] = (base, expected_version, inherit_global, profile, independent)
        from .catalog import local_state
        from .profiles import directory, view
        from .recommendations import official_templates
        from .result_protocol import output_schema
        from .scopes import global_root, is_global, metadata
        scope = metadata(self.repo)
        scope['inherits_global'] = (not independent and not is_global(self.repo) and (scope['inherits_global'] or inherit_global)
                                    and base['binding'] == read_binding(global_root()))
        return {'result_output_schema': output_schema(), 'bundle': effective['bundle'], 'provenance': effective['provenance'],
                **scope, 'restoring_inheritance': inherit_global,
                'binding': base['binding'], 'repo_root': str(self.repo.resolve()), 'base_bundle': base['bundle'],
                'overlay': overlay, 'registrations': registrations(self.repo),
                'platform_catalog': local_state(),
                'workflow_library': view(self.repo), 'workflow_directory': directory(self.repo), 'editing_profile': profile,
                'official_templates': official_templates(), 'needs_sync': False,
                'draft_id': key, 'state_revision': expected_version}

    def base(self, body):
        if body.get('draft_id'):
            require(body['draft_id'] in self.choices, '流程草稿已失效，请重新选择；已保存配置保持不变。')
            return self.choices[body['draft_id']][0]
        return base_cache(self.repo)

    def preview(self, body):
        effective = effective_cache(self.repo, self.base(body), body['overlay'])
        validate_independent_additions(effective['bundle'], body['overlay'])
        if 'validate_binding' in body:
            binding = next((b for b in effective['bundle']['bindings'] if b['id'] == body['validate_binding']), None)
            require(binding is not None and binding['scope'] == 'personal', '请选择要添加的个人插件。')

        return {key: effective[key] for key in ('bundle', 'provenance')}

    def save(self, body):
        version = self.choices.get(body.get('draft_id'), (None, body.get('state_revision')))[1]
        require(version == configuration_version(self.repo), '配置已在其他页面改变，请刷新后重新编辑，避免覆盖。')
        inherit_global = self.choices.get(body.get('draft_id'), (None, None, False))[2]
        profile = self.choices.get(body.get('draft_id'), (None, None, False, None))[3]
        independent = self.choices.get(body.get('draft_id'), (None, None, False, None, False))[4]
        save_configuration(self.repo, self.base(body), body['overlay'], inherit_global=inherit_global,
                           profile=profile, independent=independent)
        self.choices.pop(body.get('draft_id'), None)
        from .local_config import state
        return state(self.repo)
