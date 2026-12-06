"""Official local starting points and a read-only directory of team workflows."""
from __future__ import annotations

import copy
from pathlib import Path

from .contract import digest, identifier, require, validate_bundle

ROOT = Path(__file__).resolve().parents[2]


def bundled_catalog():
    from .storage import read_json
    catalog = read_json(ROOT / 'reference/workflow-plugin-catalog.json')
    resources = ('workflows/single/' + stage + '.md' for stage in ('propose', 'apply', 'archive'))
    catalog['workflow']['resources'] = {name: (ROOT / name).read_text(encoding='utf-8') for name in resources}
    return catalog


def official_templates():
    from .storage import read_json
    templates = read_json(ROOT / 'reference/workflow-templates.json')['templates']
    catalog = bundled_catalog()
    plugins = {p['id']: p for p in catalog['plugins']}
    result = copy.deepcopy(templates)
    for template in result:
        template['workflow'] = copy.deepcopy(catalog['workflow'])
        template['plugins'] = [plugins[pid] for pid in dict.fromkeys(b['plugin_id'] for b in template['bindings'])]
    return result


def official_base(binding):
    require(binding.get('kind') == 'official', 'not an official template binding')
    template_id = binding.get('template_id')
    # Saved profiles based on the retired template still refresh their original core bundle.
    require(template_id == 'acceptance-review' or any(t['id'] == template_id for t in official_templates()),
            'unknown official template')
    require(binding.get('project_id') == 'official-' + template_id, 'official template identity mismatch')
    catalog = bundled_catalog()
    bundle = {'schema_version': 1, 'project_id': binding['project_id'], 'revision': 1,
              'workflow': catalog['workflow'], 'plugins': [], 'bindings': []}
    bundle['digest'] = digest(bundle)
    return validate_bundle(bundle)


def directory(endpoint=None):
    from .local_config import catalog
    from .storage import request
    result = {'official': official_templates(), 'teams': [], 'errors': []}
    if not endpoint:
        return result
    try:
        teams = catalog(endpoint)['teams']
    except (ValueError, OSError) as exc:
        result['errors'].append(str(exc))
        return result
    for team in teams:
        item = {'id': identifier(team['id']), 'name': team['name'], 'workflows': []}
        try:
            item['workflows'] = request({'endpoint': endpoint.rstrip('/')},
                                        'teams/' + item['id'] + '/workflows')['workflows']
        except (ValueError, OSError) as exc:
            item['error'] = str(exc)
            result['errors'].append(item['name'] + ': ' + str(exc))
        result['teams'].append(item)
    return result


def template_candidate(repo, template_id, parameters=None, *, replace_personal=False):
    from .personal import empty_overlay
    from .storage import core_method_fingerprints, effective_cache
    require(replace_personal is True, '请确认以官方模板开始新的个人配置。')
    require(not (Path(repo) / 'helixharness.workspace.yaml').exists(), 'templates support single-repository Lite only')
    template = next((t for t in official_templates() if t['id'] == template_id), None)
    require(template is not None, 'unknown official template')
    parameters = parameters or {}
    require(isinstance(parameters, dict) and set(parameters) <= {b['id'] for b in template['bindings']},
            'unknown template parameters')
    binding = {'kind': 'official', 'template_id': template_id, 'project_id': 'official-' + template_id}
    base = {'bundle': official_base(binding), 'resources': {}, 'resource_digests': {},
            'core_methods': core_method_fingerprints(), 'binding': binding}
    overlay = empty_overlay()
    overlay['plugins'] = copy.deepcopy(template['plugins'])
    overlay['bindings'] = copy.deepcopy(template['bindings'])
    overlay['stages'] = copy.deepcopy(template['stages'])
    plugins = {p['id']: p for p in overlay['plugins']}
    for step in overlay['bindings']:
        step['scope'] = 'personal'
        defaults = {key: copy.deepcopy(schema['default']) for key, schema in
                    plugins[step['plugin_id']]['parameters']['properties'].items() if 'default' in schema}
        step['parameters'] = {**defaults, **step['parameters'], **parameters.get(step['id'], {})}
    effective_cache(repo, base, overlay)
    return base, overlay


def select_template(repo, template_id, parameters=None, *, replace_personal=False):
    """Explicit programmatic adoption; the editor uses template_candidate until Save."""
    base, overlay = template_candidate(repo, template_id, parameters, replace_personal=replace_personal)
    from .editor_drafts import save_configuration
    save_configuration(repo, base, overlay)
    from .local_config import state as editor_state
    return editor_state(repo)
