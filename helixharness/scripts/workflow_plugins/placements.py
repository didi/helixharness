"""Local Skill eligibility at stable lifecycle boundaries."""
from __future__ import annotations

from .contract import STAGE_BOUNDARIES, require

POSITIONS = tuple(f'{side}:{anchor}' for side, anchor in STAGE_BOUNDARIES)


def validate_positions(value):
    """Every saved registration declares its supported lifecycle boundaries."""
    require(isinstance(value, list) and bool(value)
            and all(isinstance(item, str) and item in POSITIONS for item in value)
            and len(value) == len(set(value)), '请至少选择一个有效的 Skill 适用位置，且不能重复。')
    return list(value)


def position_of(step):
    """Return a stable boundary, independent of the node's display name or id."""
    for side in ('before', 'after'):
        if side in step:
            return f'{side}:{step[side]}'
    return None


def validate_local_placements(bundle, registrations):
    """Reject disallowed local bindings even when the UI is bypassed."""
    plugins = {plugin['id']: plugin for plugin in bundle['plugins']}
    steps = {step['id']: step for step in bundle['workflow']['steps']}
    for binding in bundle['bindings']:
        source = plugins[binding['plugin_id']]['source']
        if source['kind'] != 'local':
            continue
        registration = registrations.get(source['ref'], {})
        allowed = validate_positions(registration.get('allowed_positions'))
        require(position_of(steps[binding['slot']]) in allowed,
                f"Skill {source['ref']} 不允许在节点 {binding['slot']} 执行，请调整适用位置或选择其他 Skill。")
