"""Strict, dependency-free v1 bundle and named-value schema validation."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath, PureWindowsPath


class PluginError(ValueError):
    pass


CORE = ('propose', 'apply.implementation', 'apply.final_tests', 'apply.review', 'apply.finalize', 'archive')
BEFORE_CORES = ('propose', 'apply.implementation', 'archive')
CONTEXT_PRODUCERS = {'spec': 'propose', 'tasks': 'propose', 'verify_report': 'apply.finalize'}
STAGE_BOUNDARIES = {
    ('before', 'propose'): (None, 'propose'),
    ('after', 'propose'): ('propose', 'apply.implementation'),
    ('before', 'apply.implementation'): ('propose', 'apply.implementation'),
    ('after', 'apply.finalize'): ('apply.finalize', 'archive'),
    ('before', 'archive'): ('apply.finalize', 'archive'),
    ('after', 'archive'): ('archive', None),
}
def slot_boundary(step):
    """Resolve a slot to one of the six public lifecycle boundaries."""
    require(not ('before' in step and 'after' in step), 'plugin boundary must choose before or after')
    if 'before' in step:
        position = ('before', step['before'])
    elif 'after' in step:
        position = ('after', step['after'])
    else:
        raise PluginError('插件节点必须显式声明六个阶段边界之一，不支持旧固定插槽。')
    require(position in STAGE_BOUNDARIES, 'plugin must use a Propose/Apply/Archive boundary')
    return position
IDENTIFIER = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$')
SCHEMA_KEYS = {'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'const',
               'minLength', 'maxLength', 'pattern', 'minimum', 'maximum', 'minItems', 'maxItems',
               'description', 'title', 'default', '$schema'}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise PluginError(message)


def identifier(value):
    require(isinstance(value, str) and bool(IDENTIFIER.fullmatch(value)) and value not in {'.', '..'}, 'invalid identifier')
    return value


def relative(value):
    require(isinstance(value, str) and value and '\\' not in value and not any(ord(c) < 32 for c in value), 'unsafe resource path')
    path = PurePosixPath(value)
    require(not path.is_absolute() and not PureWindowsPath(value).drive and all(p not in {'.', '..'} for p in value.split('/')), 'unsafe resource path')
    return value


def input_location(value):
    """Accept explicit absolute paths or portable repository-relative paths."""
    require(isinstance(value, str) and value and '\\' not in value
            and not any(ord(c) < 32 for c in value), 'invalid input path')
    if Path(value).is_absolute() or PurePosixPath(value).is_absolute():
        require('..' not in PurePosixPath(value).parts, 'invalid input path')
        return value
    return relative(value)


def schema_check(schema):
    require(isinstance(schema, dict) and set(schema) <= SCHEMA_KEYS, 'unsupported JSON Schema keywords')
    require(schema.get('type') in {'object', 'array', 'string', 'integer', 'number', 'boolean', 'null'}, 'schema requires explicit supported type')
    if schema['type'] == 'object':
        require(isinstance(schema.get('properties', {}), dict), 'invalid schema properties')
        for child in schema.get('properties', {}).values():
            schema_check(child)
        required = schema.get('required', [])
        require(isinstance(required, list) and len(required) == len(set(required)) and set(required) <= set(schema.get('properties', {})), 'invalid required fields')
        require(type(schema.get('additionalProperties', True)) is bool, 'additionalProperties must be boolean')
    if schema['type'] == 'array':
        schema_check(schema.get('items'))
    if 'pattern' in schema:
        try:
            re.compile(schema['pattern'])
        except (TypeError, re.error) as exc:
            raise PluginError('invalid schema pattern') from exc


def json_equal(left, right):
    if type(left) in {int, float} and type(right) in {int, float}:
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return set(left) == set(right) and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def validate(value, schema, label='value'):
    schema_check(schema)
    types = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
             'string': lambda v: isinstance(v, str), 'integer': lambda v: type(v) is int or (type(v) is float and v.is_integer()),
             'number': lambda v: type(v) in {int, float}, 'boolean': lambda v: type(v) is bool,
             'null': lambda v: v is None}
    require(types[schema['type']](value), f'{label}: wrong type')
    if 'enum' in schema:
        require(any(json_equal(value, v) for v in schema['enum']), f'{label}: outside enum')
    if 'const' in schema:
        require(json_equal(value, schema['const']), f'{label}: wrong const')
    if isinstance(value, dict):
        require(set(schema.get('required', [])) <= set(value), f'{label}: required value missing')
        props = schema.get('properties', {})
        require(schema.get('additionalProperties', True) or set(value) <= set(props), f'{label}: unknown fields')
        for name in set(value) & set(props):
            validate(value[name], props[name], f'{label}.{name}')
    if isinstance(value, list):
        for child in value:
            validate(child, schema['items'], label + '[]')
        require(len(value) >= schema.get('minItems', 0) and len(value) <= schema.get('maxItems', 1000000), f'{label}: array size')
    if isinstance(value, str):
        require(len(value) >= schema.get('minLength', 0) and len(value) <= schema.get('maxLength', 100000000), f'{label}: string length')
        require('pattern' not in schema or re.search(schema['pattern'], value), f'{label}: pattern mismatch')
    if type(value) in {int, float}:
        require(value >= schema.get('minimum', float('-inf')) and value <= schema.get('maximum', float('inf')), f'{label}: numeric bounds')


def compatible(output: dict, target: dict) -> bool:
    """Conservative implication for the supported schema subset, checked again on runtime values."""
    def accepts(value, schema):
        try:
            validate(value, schema)
            return True
        except PluginError:
            return False
    if "const" in output:
        return accepts(output["const"], target)
    if "enum" in output:
        return all(accepts(item, target) for item in output["enum"])
    if "const" in target or "enum" in target:
        return False
    output_type, target_type = output.get("type"), target.get("type")
    if target_type and output_type != target_type and (output_type, target_type) != ("integer", "number"):
        return False
    for key in ("minimum", "minLength", "minItems"):
        if key in target and output.get(key, float("-inf")) < target[key]:
            return False
    for key in ("maximum", "maxLength", "maxItems"):
        if key in target and output.get(key, float("inf")) > target[key]:
            return False
    if "pattern" in target and output.get("pattern") != target["pattern"]:
        return False
    if "items" in target:
        if not isinstance(output.get("items"), dict) or not compatible(output["items"], target["items"]):
            return False
    if target_type == "object" or "properties" in target:
        if not set(target.get("required", [])) <= set(output.get("required", [])):
            return False
        source_props, target_props = output.get("properties", {}), target.get("properties", {})
        source_extra, target_extra = output.get("additionalProperties", True), target.get("additionalProperties", True)
        for name, expected in target_props.items():
            if name in source_props:
                if not compatible(source_props[name], expected):
                    return False
            elif source_extra is not False:
                if not isinstance(source_extra, dict) or not compatible(source_extra, expected):
                    return False
        if target_extra is False:
            if source_extra is not False or set(source_props) - set(target_props):
                return False
        elif isinstance(target_extra, dict):
            if source_extra is True or (isinstance(source_extra, dict) and not compatible(source_extra, target_extra)):
                return False
            if any(not compatible(value, target_extra) for name, value in source_props.items() if name not in target_props):
                return False
    return True




def validate_bundle(bundle):
    require(isinstance(bundle, dict) and set(bundle) == {'schema_version', 'project_id', 'revision', 'workflow', 'plugins', 'bindings', 'digest'}, 'invalid bundle fields')
    require(type(bundle['schema_version']) is int and bundle['schema_version'] == 1, 'unsupported bundle version')
    identifier(bundle['project_id'])
    require(type(bundle['revision']) is int and bundle['revision'] > 0, 'invalid revision')
    require(bundle['digest'] == digest({k: v for k, v in bundle.items() if k != 'digest'}), 'bundle digest mismatch')
    workflow = bundle['workflow']
    require(isinstance(workflow, dict) and set(workflow) <= {'id', 'version', 'steps', 'description', 'resources', 'revalidation'}, 'invalid workflow fields')
    require(workflow.get('revalidation') in {None, 'code-change-v1'}, 'unsupported revalidation protocol')
    identifier(workflow.get('id'))
    require(isinstance(workflow.get('version'), str) and workflow['version'], 'missing workflow version')
    resources = workflow.get('resources')
    expected_resources = {'workflows/single/' + stage + '.md' for stage in ('propose', 'apply', 'archive')}
    require(isinstance(resources, dict) and set(resources) == expected_resources, 'official workflow resources incomplete')
    for name, body in resources.items():
        relative(name)
        require(isinstance(body, str) and 0 < len(body.encode()) <= 1024 * 1024, 'invalid official workflow body')
        expected = [core for core in BEFORE_CORES if name == 'workflows/single/' + core.split('.')[0] + '.md']
        actual = re.findall(r'<!-- helixharness:core:([a-z_.]+):before -->', body)
        require(actual == expected, 'official workflow core markers missing, duplicated or reordered')
        after = re.findall(r'<!-- helixharness:core:([a-z_.]+):after -->', body)
        end = 'apply.finalize' if name.endswith('/apply.md') else expected[0]
        require(after == [end], 'official workflow after-core marker missing, duplicated or reordered')
        require(all(f'<!-- {marker} -->' in body for marker in ('helixharness:lifecycle-boundaries', 'helixharness:plugin-execution:resource-agent',
                'helixharness:workflow-extensions:team-personal', 'helixharness:stage-boundaries',
                'helixharness:supplemental-context', 'helixharness:artifact-reading')),
                '流程不符合当前插件协议，请重新创建工作流。')
    steps = workflow.get('steps')
    require(isinstance(steps, list), 'missing workflow steps')
    require([s.get('id') for s in steps if s.get('kind') == 'core'] == list(CORE), 'protected core order changed')
    slots, seen, after_tests = {}, set(), False
    for step in steps:
        require(isinstance(step, dict) and set(step) <= {'id', 'kind', 'stage', 'allow_code_writes', 'name', 'description', 'resource', 'block_id', 'independent', 'before', 'after'}, 'unknown workflow step field')
        identifier(step.get('id'))
        require(step['id'] not in seen and step.get('kind') in {'core', 'slot'}, 'duplicate/invalid step')
        seen.add(step['id'])
        require(step.get('stage') in {'propose', 'apply', 'archive', 'custom'}, 'invalid step stage')
        if step.get('stage') == 'custom':
            require(step['kind'] == 'slot' and step.get('independent') is True and step['id'].startswith('custom.'), 'invalid independent stage')
            preceding = [s['id'] for s in steps[:steps.index(step)] if s['kind'] == 'core']
            following = [s['id'] for s in steps[steps.index(step) + 1:] if s['kind'] == 'core']
            side = 'before' if 'before' in step else 'after'
            anchor = step.get(side)
            require(not ('before' in step and 'after' in step) and
                    STAGE_BOUNDARIES.get((side, anchor)) ==
                    (preceding[-1] if preceding else None, following[0] if following else None),
                    'independent stage must follow a lifecycle boundary')
            if anchor == 'archive' and side == 'after':
                require(not step.get('allow_code_writes'), 'post-archive stages are read-only')
        if step['kind'] == 'core':
            require(step['stage'] == step['id'].split('.')[0], 'core stage mismatch')
        else:
            require(step.get('stage') == 'custom' and step.get('independent') is True, '固定挂载入口已移除；插件只能使用独立阶段。')
            preceding = [s['id'] for s in steps[:steps.index(step)] if s['kind'] == 'core']
            following = [s['id'] for s in steps[steps.index(step) + 1:] if s['kind'] == 'core']
            require(STAGE_BOUNDARIES[slot_boundary(step)] ==
                    (preceding[-1] if preceding else None, following[0] if following else None),
                    'Apply internal plugin slots are unsupported; move the plugin to a lifecycle boundary for new features; keep existing frozen plans unchanged')
            require(type(step.get('allow_code_writes')) is bool, 'slot write permission missing')
            require(not after_tests or not step['allow_code_writes'] or workflow.get('revalidation') == 'code-change-v1', 'slot after final tests permits code writes without revalidation')
            slots[step['id']] = step
        if step['id'] == 'apply.final_tests':
            after_tests = True
    archive_index = next(i for i, s in enumerate(steps) if s['id'] == 'archive')
    require(all(s.get('independent') and s.get('after') == 'archive' for s in steps[archive_index + 1:]),
            'only independent post-archive stages can follow archive')
    plugins = {}
    require(isinstance(bundle['plugins'], list) and isinstance(bundle['bindings'], list), 'invalid plugins/bindings')
    for plugin in bundle['plugins']:
        require(isinstance(plugin, dict) and set(plugin) <= {'id', 'name', 'version', 'source', 'slots', 'inputs', 'outputs', 'parameters', 'permissions', 'description', 'adapter', 'requirements'}, 'unknown plugin fields')
        pid = identifier(plugin.get('id'))
        require(pid not in plugins, 'duplicate plugin')
        require(isinstance(plugin.get('name'), str) and isinstance(plugin.get('version'), str), 'plugin identity missing')
        require(isinstance(plugin.get('slots'), list) and bool(plugin['slots']) and set(plugin['slots']) <= set(slots), 'unsupported plugin slot')
        for key in ('inputs', 'outputs', 'parameters'):
            schema_check(plugin.get(key))
            require(plugin[key]['type'] == 'object', f'{key} must be named object schema')
        from .adapters import validate_adapter
        validate_adapter(plugin)
        permission = plugin.get('permissions')
        require(isinstance(permission, dict) and set(permission) == {'read_project', 'write_project', 'network'} and all(type(v) is bool for v in permission.values()), 'invalid permissions')
        source = plugin.get('source')
        require(isinstance(source, dict) and source.get('kind') in {'local', 'package', 'installed'}, 'invalid source')
        if source['kind'] == 'package':
            from .resources import validate_resource
            require(set(source) <= {'kind', 'ref', 'entry', 'files', 'executables'}, 'invalid package source')
            resource = {key: source[key] for key in ('entry', 'files', 'executables') if key in source}
            validate_resource(resource)
            require(source['ref'] == digest(resource), 'package digest mismatch')
        elif source['kind'] == 'installed':
            from .installations import validate_reference
            validate_reference(source)
            require(source['version'] == plugin['version'], 'installed plugin version mismatch')
        else:
            require(set(source) == {'kind', 'ref'}, 'unknown source fields')
            identifier(source['ref'])
        plugins[pid] = plugin
    previous, positions, last_pos = {}, {s['id']: n for n, s in enumerate(steps)}, -1
    for binding in bundle['bindings']:
        require(isinstance(binding, dict) and set(binding) - {'core_context', 'trigger'} == {'id', 'plugin_id', 'slot', 'required', 'scope', 'parameters', 'inputs'}, 'invalid binding fields')
        require(binding.get('trigger', 'auto') in ('auto', 'manual'), '触发方式必须是 auto 或 manual。')
        bid = identifier(binding['id'])
        require(bid not in previous and binding['plugin_id'] in plugins, 'duplicate binding or unknown plugin')
        plugin = plugins[binding['plugin_id']]
        require(binding['slot'] in plugin['slots'], 'binding slot unsupported')
        position = positions[binding['slot']]
        require(position >= last_pos, 'binding order contradicts workflow')
        last_pos = position
        context = binding.get('core_context', {})
        require(isinstance(context, dict), 'core_context must map output names to core stages')
        for output, targets in context.items():
            require(output in plugin['outputs'].get('required', []), 'core context output must be declared and required')
            require(isinstance(targets, list) and bool(targets) and all(isinstance(t, str) for t in targets)
                    and len(targets) == len(set(targets)), 'invalid core context targets')
            for target in targets:
                require(target in {'propose', 'apply', 'archive'}, 'unknown core context stage')
                first_core = 'apply.implementation' if target == 'apply' else target
                require(position < positions[first_core], 'core context producer must precede target stage')
        require(type(binding['required']) is bool and binding['scope'] in {'team', 'personal'}, 'invalid binding policy')
        require(not plugin['permissions']['write_project'] or slots[binding['slot']]['allow_code_writes'], 'plugin write permission exceeds slot')
        # Required values may be supplied at execution; malformed supplied values cannot.
        validate(binding['parameters'], {**plugin['parameters'], 'required': []}, bid + '.parameters')
        require(isinstance(binding['inputs'], dict), 'binding inputs must be named')
        props = plugin['inputs'].get('properties', {})
        require(set(plugin['inputs'].get('required', [])) <= set(binding['inputs']) <= set(props), 'missing/unknown input binding')
        for name, ref in binding['inputs'].items():
            if name == 'manual_results':
                require(ref == {'context': 'manual_results'}, 'human results must use explicit local manual_results context')
            require(isinstance(ref, dict), 'invalid input reference')
            if set(ref) == {'literal'}:
                validate(ref['literal'], props[name], bid + '.' + name)
            elif set(ref) in ({'file'}, {'file_path'}, {'directory'}):
                kind = next(iter(ref))
                input_location(ref[kind])
                require(props[name]['type'] == 'string', 'file/directory input must be text')
                require(plugin['permissions']['read_project'], 'file/directory input requires read_project')
            elif set(ref) == {'context'}:
                require(ref['context'] in {'feature', 'spec', 'tasks', 'code', 'verify_report', 'environment', 'manual_results'}, 'unknown context input')
                producer = CONTEXT_PRODUCERS.get(ref['context'])
                require(producer is None or positions[producer] < position,
                        f"输入依赖 {ref['context']} 在当前阶段尚未生成，请选择前置产物或调整插件位置。")
                context_type = {'environment': 'object', 'manual_results': 'array'}.get(ref['context'], 'string')
                require(props[name]['type'] == context_type, 'input schema type does not match its context')
            else:
                require(set(ref) == {'artifact'} and isinstance(ref['artifact'], str) and '.' in ref['artifact'], 'invalid artifact reference')
                source_bid, output_name = ref['artifact'].rsplit('.', 1)
                require(source_bid in previous,
                        f"「{plugin['name']}」引用的前置节点不存在或位于其后；请先恢复前置节点、调整顺序或修改材料来源，再保存。")
                require(binding.get('trigger', 'auto') == 'manual' or previous[source_bid].get('trigger', 'auto') != 'manual',
                        '自动插件不能依赖手动插件的产物；请将下游也改为手动触发，或更换输入来源。')
                outputs = plugins[previous[source_bid]['plugin_id']]['outputs'].get('properties', {})
                producer_plugin = plugins[previous[source_bid]['plugin_id']]
                require(output_name in producer_plugin['outputs'].get('required', []), 'artifact producer output must be required')
                require(output_name in outputs and compatible(outputs[output_name], props[name]), 'artifact schema incompatible')
        previous[bid] = binding
    return bundle
