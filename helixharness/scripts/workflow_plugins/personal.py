"""Local-only personal additions layered over a separately verified team bundle."""
from __future__ import annotations

import copy

from .contract import STAGE_BOUNDARIES, digest, identifier, require, validate_bundle


def empty_overlay():
    return {'schema_version': 1, 'plugins': [], 'bindings': [], 'stages': [], 'overrides': {}}


def validate_independent_additions(bundle, overlay):
    """Reject retired authoring positions without changing frozen execution contracts."""
    stages = {step['id'] for step in bundle['workflow']['steps'] if step.get('independent') is True}
    require(all(binding['slot'] in stages for binding in overlay['bindings']),
            '固定挂载入口已移除；请将个人插件放入独立阶段后再保存。')


def overlay_path(repo):
    from .storage import repository_binding_path
    return repository_binding_path(repo).with_name('personal.json')


def read_overlay(repo):
    from .storage import read_json
    from .scopes import inherits, inherited_overlay
    if inherits(repo):
        return inherited_overlay(repo)
    path = overlay_path(repo)
    return read_json(path) if path.exists() else empty_overlay()


def merge(base, overlay):
    validate_bundle(base)
    require(isinstance(overlay, dict) and set(empty_overlay()) <= set(overlay) <= set(empty_overlay()) | {'base_bindings'}, 'invalid personal config fields')
    require(type(overlay['schema_version']) is int and overlay['schema_version'] == 1, 'invalid personal config version')
    require(all(isinstance(overlay[k], list) for k in ('plugins', 'bindings', 'stages')) and isinstance(overlay['overrides'], dict), 'invalid personal config collections')
    result = copy.deepcopy(base)
    sources = {b['id']: 'team' for b in base['bindings']}
    steps = result['workflow']['steps']
    stage_ids = {s['id'] for s in steps}
    anchors = {}
    for stage in overlay['stages']:
        require(isinstance(stage, dict) and set(stage) - {'allow_code_writes'} in
                ({'id', 'name', 'after'}, {'id', 'name', 'before'}),
                'invalid personal stage')
        sid = identifier(stage['id'])
        require(sid.startswith('custom.') and sid not in stage_ids, 'personal stage must have unique custom.* id')
        side = 'before' if 'before' in stage else 'after'
        placement = (side, stage[side])
        require(placement in STAGE_BOUNDARIES and isinstance(stage['name'], str) and bool(stage['name'].strip()) and type(stage.get('allow_code_writes', False)) is bool, 'invalid personal stage placement')
        if placement in anchors:
            position = next(i for i, s in enumerate(steps) if s['id'] == anchors[placement]) + 1
        elif side == 'before':
            # Include the stage's existing leading slots, not just its first core.
            position = next(i for i, s in enumerate(steps) if s['stage'] == stage[side].split('.')[0])
        else:
            position = next(i for i, s in enumerate(steps) if s['id'] == stage[side]) + 1
        steps.insert(position, {'id': sid, 'name': stage['name'], 'kind': 'slot', 'stage': 'custom', 'independent': True, side: stage[side], 'allow_code_writes': False})
        anchors[placement] = sid
        stage_ids.add(sid)
        result['workflow']['revalidation'] = 'code-change-v1'
    team_bindings = {b['id']: b for b in result['bindings']}
    disabled = set()
    for bid, override in overlay['overrides'].items():
        require(bid in team_bindings, f'personal override conflict: team binding {bid} was removed; reset its override')
        fingerprints = overlay.get('base_bindings', {})
        require(isinstance(fingerprints, dict), 'invalid override fingerprints')
        require(bid not in fingerprints or fingerprints[bid] == binding_fingerprint(base, bid), f'personal override conflict: team binding {bid} changed; reset and review its override')
        require(isinstance(override, dict) and set(override) <= {'parameters', 'disabled'}, 'only parameters and optional disable may override a team binding')
        binding = team_bindings[bid]
        if 'disabled' in override:
            require(type(override['disabled']) is bool, 'disabled must be boolean')
            require(not override['disabled'] or not binding['required'], f'mandatory team binding {bid} cannot be disabled')
            if override['disabled']:
                disabled.add(bid)
        if 'parameters' in override:
            require(isinstance(override['parameters'], dict), 'parameter override must be an object')
            binding['parameters'].update(copy.deepcopy(override['parameters']))
        if override:
            sources[bid] = 'team + personal override'
    result['bindings'] = [b for b in result['bindings'] if b['id'] not in disabled]
    for plugin in overlay['plugins']:
        require(isinstance(plugin, dict) and plugin.get('id') not in {p['id'] for p in result['plugins']}, 'personal plugin conflicts with team plugin')
        result['plugins'].append(copy.deepcopy(plugin))
    for binding in overlay['bindings']:
        require(isinstance(binding, dict) and binding.get('id') not in sources, 'personal binding conflicts with team binding')
        require(binding.get('scope') == 'personal', 'personal additions require personal scope')
        result['bindings'].append(copy.deepcopy(binding))
        sources[binding['id']] = 'personal'
    positions = {s['id']: i for i, s in enumerate(steps)}
    require(all(b.get('slot') in positions for b in result['bindings']), 'personal binding targets a missing stage')
    result['bindings'].sort(key=lambda b: positions[b['slot']])
    # Local personal Skills follow their instructions within the execution
    # boundary. The compiler derives capabilities from the current placement.
    personal_ids = {stage['id'] for stage in overlay['stages']}
    personal_plugins = {plugin['id'] for plugin in overlay['plugins']}
    slots = {step['id']: step for step in steps}
    archive_position = positions['archive']
    for plugin in result['plugins']:
        if plugin['id'] not in personal_plugins or plugin.get('source', {}).get('kind') != 'local':
            continue
        permission = plugin.get('permissions')
        require(isinstance(permission, dict) and set(permission) == {'read_project', 'write_project', 'network'}
                and all(type(value) is bool for value in permission.values()), 'invalid permissions')
        bound_slots = [binding['slot'] for binding in result['bindings'] if binding['plugin_id'] == plugin['id']]
        # Shared descriptors use the strictest boundary; the editor isolates
        # descriptor edits when instances need different capabilities.
        writable = bool(bound_slots) and all(
            positions[slot] < archive_position
            and (slot in personal_ids or slots[slot].get('allow_code_writes') is True)
            for slot in bound_slots
        )
        plugin['permissions'] = {'read_project': True, 'write_project': writable, 'network': True}
    writers = {plugin['id'] for plugin in result['plugins']
               if plugin.get('permissions', {}).get('write_project') is True}
    writer_slots = {binding['slot'] for binding in result['bindings'] if binding['plugin_id'] in writers}
    for step in steps:
        if step['id'] in personal_ids:
            step['allow_code_writes'] = step['id'] in writer_slots
    result['digest'] = digest({k: v for k, v in result.items() if k != 'digest'})
    validate_bundle(result)
    provenance = {'team_base_digest': base['digest'], 'personal_overlay_hash': digest(overlay),
                  'sources': sources, 'disabled_bindings': sorted(disabled),
                  'stage_sources': {s['id']: ('team' if s['id'] in {v['id'] for v in base['workflow']['steps']} else 'personal') for s in steps},
                  'plugin_sources': {p['id']: ('team' if p['id'] in {v['id'] for v in base['plugins']} else 'personal') for p in result['plugins']}}
    return result, provenance


def binding_fingerprint(base, bid):
    binding = next(b for b in base['bindings'] if b['id'] == bid)
    plugin = next(p for p in base['plugins'] if p['id'] == binding['plugin_id'])
    return digest({'binding': binding, 'plugin': plugin})


def save_overlay(repo, overlay):
    from .scopes import inherits
    if inherits(repo):
        from .editor_drafts import save_configuration
        from .storage import base_cache, effective_cache
        base = base_cache(repo)
        save_configuration(repo, base, overlay)
        return effective_cache(repo, base)
    from .storage import base_cache, effective_cache, write_json
    base = base_cache(repo)
    overlay = copy.deepcopy(overlay)
    merge(base['bundle'], overlay)
    overlay['base_bindings'] = {bid: binding_fingerprint(base['bundle'], bid) for bid in overlay['overrides']}
    cache = effective_cache(repo, base, overlay)
    validate_independent_additions(cache['bundle'], overlay)
    write_json(overlay_path(repo), overlay)
    return cache


def preview(repo, overlay=None):
    from .storage import base_cache
    base = base_cache(repo)
    bundle, provenance = merge(base['bundle'], read_overlay(repo) if overlay is None else overlay)
    return {'bundle': bundle, 'provenance': provenance}
