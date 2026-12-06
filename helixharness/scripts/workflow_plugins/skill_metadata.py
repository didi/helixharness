"""Read local Skill display metadata without changing registration IDs or snapshots."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .contract import PluginError
from .resources import excluded
from .storage import registrations, safe_path


def frontmatter_metadata(text: str) -> dict[str, str]:
    """Read plain, quoted and multiline display scalars; never interpret YAML objects."""
    lines = text.lstrip('\ufeff').splitlines()
    if not lines or lines[0].strip() != '---':
        return {}
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == '---'), None)
    if end is None:
        return {}
    lines = lines[1:end]
    result = {}
    for key in ('name', 'description'):
        matches = [(i, line.split(':', 1)[1].strip()) for i, line in enumerate(lines)
                   if line.startswith(key + ':')]
        if len(matches) != 1:
            continue
        index, raw = matches[0]
        # Comments are removed only outside quotes, so a quoted '#' stays literal.
        if raw.startswith('"'):
            try:
                value, consumed = json.JSONDecoder().raw_decode(raw)
            except ValueError:
                continue
            if raw[consumed:].strip() and not raw[consumed:].lstrip().startswith('#'):
                continue
        elif raw.startswith("'"):
            match = re.fullmatch(r"'((?:[^']|'')*)'\s*(?:#.*)?", raw)
            if not match:
                continue
            value = match[1].replace("''", "'")
        else:
            raw = re.split(r'\s+#', raw, maxsplit=1)[0].strip()
            if raw.startswith('#') or raw.lower() in {'', 'null', '~', 'true', 'false'}:
                continue
            if re.fullmatch(r'[>|][+-]?', raw):
                block = []
                for line in lines[index + 1:]:
                    if line and not line[0].isspace():
                        break
                    block.append(line.strip())
                value = ' '.join(block)
            elif raw[0] in '[{&*!' or re.fullmatch(r'[-+]?\d+(?:\.\d+)?', raw):
                continue
            else:
                value = raw
                for line in lines[index + 1:]:
                    if line and not line[0].isspace():
                        break
                    value += ' ' + line.strip()
        if isinstance(value, str) and value.strip() and '\ufffd' not in value:
            result[key] = ' '.join(value.split())
    return result


def described_registrations(repo: Path) -> dict:
    """Enrich even old registrations on read; unavailable Skills retain a directory label."""
    result = {}
    for skill_id, source in registrations(repo).items():
        fields = {}
        root, entry = Path(source['root']), source.get('entry', 'SKILL.md')
        try:
            if not excluded(entry):
                with safe_path(root, entry).open('rb') as stream:
                    fields = frontmatter_metadata(stream.read(65536).decode('utf-8-sig', errors='replace'))
        except (PluginError, OSError, UnicodeError):
            pass  # A display lookup must not make other registrations unavailable.
        result[skill_id] = {**source, 'name': fields.get('name') or root.name or skill_id,
                            'description': fields.get('description', '')}
    return result
