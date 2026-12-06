"""Readable attempt paths tied to frozen workflow nodes and stable identities."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from pathlib import Path

from .contract import digest, identifier, require
from .storage import safe_path

POSITIONS = {
    'before:propose': '需求确认前', 'after:propose': '需求确认后',
    'before:apply.implementation': '实现与验证前', 'after:apply.finalize': '实现与验证后',
    'before:archive': '归档前', 'after:archive': '归档后',
}


def binding_labels(bundle, binding):
    """Use the frozen configuration's node name, never today's editable settings."""
    step = next((s for s in bundle['workflow']['steps'] if s['id'] == binding['slot']), {})
    plugin = next((p for p in bundle['plugins'] if p['id'] == binding['plugin_id']), {})
    placement = next((side + ':' + step[side] for side in ('before', 'after') if step.get(side)), '')
    position = POSITIONS.get(placement) or step.get('name') or binding['slot']
    name = step.get('name') if step.get('independent') else plugin.get('name')
    return {'position': position, 'node_name': name or plugin.get('name') or binding['id']}


def component(value, limit=90):
    """Keep readable Unicode while respecting filesystem component byte limits."""
    value = unicodedata.normalize('NFC', value)
    value = ''.join('-' if c in '/\\:*?"<>|' or unicodedata.category(c).startswith('C') else c for c in value)
    value = re.sub(r'\s+', '-', value).strip(' .-')
    return value.encode('utf-8')[:limit].decode('utf-8', errors='ignore').rstrip(' .-') or '未命名'


def binding_suffix(binding_id):
    identifier(binding_id)
    return '__' + digest(binding_id)[:16]


def new_attempt_path(bundle, binding, attempt_id, number):
    labels = binding_labels(bundle, binding)
    folder = component(labels['position'], 60) + '__' + component(labels['node_name']) + binding_suffix(binding['id'])
    # Include the UTC offset so the directory is understandable in Finder and
    # chronology remains correct if the machine timezone changes between runs.
    nanoseconds = int(attempt_id.split('-', 1)[0])
    started = datetime.fromtimestamp(nanoseconds // 1_000_000_000).astimezone()
    stamp = started.strftime('%Y%m%d-%H%M%S') + f'.{nanoseconds % 1_000_000_000:09d}' + started.strftime('%z')
    name = stamp + f'__第{number:03d}次__' + attempt_id[-12:]
    return 'attempts/' + folder + '/' + name


def attempt_directory(root, receipt):
    """Resolve the controller-recorded directory without deriving it from names."""
    identifier(receipt.get('binding_id'))
    identifier(receipt.get('attempt_id'))
    relative = receipt.get('attempt_path')
    require(isinstance(relative, str), 'attempt directory is missing')
    path = safe_path(root, relative)
    require(len(Path(relative).parts) == 3 and Path(relative).parts[0] == 'attempts', 'invalid attempt path')
    return path


def attempt_order(path):
    """Order by the exact instant, including timezone and nanosecond precision."""
    name = path.parent.name
    match = re.fullmatch(r'(\d{8}-\d{6})\.(\d{9})([+-]\d{4})__第\d+次__[0-9a-f]{12}', name)
    if match:
        try:
            stamp = datetime.strptime(match[1] + match[3], '%Y%m%d-%H%M%S%z')
            return int(stamp.timestamp()) * 1_000_000_000 + int(match[2].ljust(9, '0')), name
        except ValueError:
            pass
    return 0, name


def receipt_paths(root, binding_id):
    """Locate a node's attempts by its stable suffix, independent of its label."""
    folder = safe_path(root, 'attempts')
    suffix = binding_suffix(binding_id)
    paths = []
    for candidate in folder.glob('*' + suffix):
        candidate = safe_path(folder, candidate.name)
        paths.extend(candidate.glob('*/receipt.json'))
    return sorted(paths, key=attempt_order)
