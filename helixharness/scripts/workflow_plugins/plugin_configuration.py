"""Deferred plugin parameters, scoped to a frozen feature and checked on resume."""
from __future__ import annotations

import sys
from pathlib import Path

from .contract import require, validate
from .storage import feature_state, read_json, safe_path, write_json


def parameters(repo, feature, binding, plugin):
    from .runtime import feature_root
    path = safe_path(feature_root(repo, feature), 'plugin-configuration/' + binding['id'] + '.json')
    defaults = {k: v['default'] for k, v in plugin['parameters'].get('properties', {}).items() if 'default' in v}
    return {**defaults, **binding['parameters'], **(read_json(path) if path.exists() else {})}


def configuration_request(repo, feature, binding, plugin, host, inputs):
    values = parameters(repo, feature, binding, plugin)
    schema = plugin['parameters']
    missing = [{'key': key, 'label': schema['properties'][key].get('title', key),
                'schema': schema['properties'][key]} for key in schema.get('required', []) if key not in values]
    if not missing:
        validate(values, schema, binding['id'] + '.parameters')
        return None
    prefix = [sys.executable, str(Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'), '--repo-root', str(repo)]
    command = 'run-plugin' if binding.get('trigger') == 'manual' else 'run-slot'
    target = ['--binding', binding['id']] if command == 'run-plugin' else ['--slot', binding['slot']]
    return {'action': 'configure_plugin', 'ready': False, 'status': 'pending', 'binding_id': binding['id'],
            'missing_configuration': missing,
            'message': '插件执行已暂停。请补齐配置后继续当前流程；不能跳过或视为通过。',
            'configure_argv': prefix + ['plugin-config', '--feature', feature, '--binding', binding['id']],
            'parameters_flag': '--parameters-file',
            'resume_argv': prefix + [command, '--feature', feature, *target, '--host', host]}


def configure(repo, feature, binding_id, supplied):
    from .runtime import feature_root, lock, plugin_for, post_archive_slot
    require(isinstance(supplied, dict) and bool(supplied), '请提供需要补齐的插件参数。')
    initial = feature_state(repo, feature, freeze=False)
    selected = next((b for b in initial['bundle']['bindings'] if b['id'] == binding_id), None) if initial else None
    post_archive = selected is not None and post_archive_slot(initial, selected['slot'])
    with lock(repo, feature, post_archive=post_archive):
        plan = feature_state(repo, feature, freeze=False)
        require(plan is not None, '当前需求没有冻结工作流。')
        binding = next((b for b in plan['bundle']['bindings'] if b['id'] == binding_id), None)
        require(binding is not None, '当前需求不存在此插件节点。')
        plugin = plugin_for(plan, binding)
        values = {**parameters(repo, feature, binding, plugin), **supplied}
        validate(values, {**plugin['parameters'], 'required': []}, binding_id + '.parameters')
        write_json(safe_path(feature_root(repo, feature), 'plugin-configuration/' + binding_id + '.json'), values)
    return {'action': 'plugin_configured', 'ready': False, 'feature': feature, 'binding_id': binding_id,
            'next_action': 'recheck_current_boundary', 'message': '参数已保存，请立即续跑原流程边界；保存配置不代表执行通过。'}
