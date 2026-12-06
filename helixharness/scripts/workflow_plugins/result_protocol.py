"""Unified Agent verdicts; Skill artifacts stay at their original locations."""
from __future__ import annotations

from pathlib import Path

from .contract import require, validate
from .storage import filesystem_path

KIND = 'agent-receipt'


def output_schema():
    from .storage import read_json
    return read_json(Path(__file__).resolve().parents[2] / 'reference/plugin-result-outputs.json')


def uses_receipt(plugin):
    return isinstance(plugin.get('adapter'), dict) and plugin['adapter'].get('kind') == KIND


def validate_contract(plugin):
    adapter = plugin.get('adapter')
    unified = (isinstance(adapter, dict) and set(adapter) == {'kind', 'version', 'require_artifacts'}
               and adapter['kind'] == KIND
               and type(adapter['version']) is int and adapter['version'] == 2
               and type(adapter['require_artifacts']) is bool)
    require(unified, '旧插件输出协议已移除，请重新添加插件并配置输入和产物引用；仅支持统一执行结论。')
    require(plugin.get('source', {}).get('kind') != 'builtin', 'built-in plugins keep their native output contract')
    require(plugin['outputs'] == output_schema(), '插件输出必须使用统一执行结论，请重新添加插件并配置产物引用。')
    return adapter


def result_schema(plugin, binding, request_id):
    validate_contract(plugin)
    schema = {'type': 'object', 'additionalProperties': False,
            'required': ['schema_version', 'plugin_id', 'binding_id', 'execution_id', 'execution_status', 'summary'],
            'properties': {
                'schema_version': {'type': 'integer', 'const': 1},
                'plugin_id': {'type': 'string', 'const': plugin['id']},
                'binding_id': {'type': 'string', 'const': binding['id']},
                'execution_id': {'type': 'string', 'const': request_id},
                'execution_status': {'type': 'string', 'enum': ['completed', 'error', 'unknown']},
                'summary': {'type': 'string', 'minLength': 1},
                'check': {'type': 'string', 'enum': ['pass', 'fail', 'unknown']},
                'artifacts': output_schema()['properties']['artifacts'],
            }}
    return schema


def template(plugin, binding, request_id):
    validate_contract(plugin)
    value = {'schema_version': 1, 'plugin_id': plugin['id'], 'binding_id': binding['id'],
             'execution_id': request_id, 'execution_status': 'unknown',
             'summary': '尚未执行；执行后根据真实结果填写。', 'artifacts': [], 'check': 'unknown'}
    return value


def validate_artifact_paths(artifacts, forbidden_roots=(), allowed_roots=()):
    """Validate references without relocating, reading or recursively scanning artifacts."""
    names = set()
    normalized = []
    for artifact in artifacts:
        name = artifact['name']
        require(name.strip() and name not in names, 'artifact names must be nonempty and unique')
        names.add(name)
        path = Path(artifact['path'])
        require(path.is_absolute() and '..' not in path.parts, 'artifact path must be an absolute actual path')
        path = path.resolve(strict=True)
        identity = filesystem_path(path)
        require(any(identity.is_relative_to(filesystem_path(root)) for root in allowed_roots)
                or not any(identity.is_relative_to(filesystem_path(root)) for root in forbidden_roots),
                'controller files cannot be declared as Skill artifacts')
        require(path.is_file() if artifact['kind'] == 'file' else path.is_dir(),
                'artifact missing or wrong file/directory type')
        normalized.append({**artifact, 'path': str(path)})
    return normalized


def collect_receipt(plugin, binding, request_id, result_file, *, forbidden_roots=(), allowed_roots=()):
    from .adapters import _json, _read_output
    root = Path(result_file).parent
    raw, _ = _read_output(root, Path(result_file).name)
    value = _json(raw)
    validate(value, result_schema(plugin, binding, request_id), 'plugin-result')
    require(value['summary'].strip(), 'receipt summary must explain the execution outcome')
    check = value.get('check', 'unknown')
    artifacts = validate_artifact_paths(value.get('artifacts', []), forbidden_roots, allowed_roots)
    status = value['execution_status']
    if status != 'completed':
        require(check != 'pass', 'incomplete execution cannot claim a passed check')
    else:
        require('check' in value, 'plugin must explicitly report pass/fail/unknown')
    business = ('fail' if status == 'error' else 'unknown') if status != 'completed' else check
    if plugin['adapter']['require_artifacts'] and business == 'pass':
        require(bool(artifacts), '插件要求生成产物，但没有交付实际文件或目录。')
    outputs = {'summary': value['summary'], 'check': check, 'artifacts': artifacts}
    validate(outputs, output_schema(), 'standard receipt outputs')
    return {'business_result': business, 'outputs': outputs}, status
