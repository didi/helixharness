"""Synthetic plugin catalog used by workflow tests."""
from workflow_plugins.contract import digest
from workflow_plugins.recommendations import bundled_catalog
from workflow_plugins.result_protocol import output_schema

STRING = {'type': 'string'}


def fixture_bundle(required=True):
    workflow = bundled_catalog()['workflow']
    # Fixtures use the same explicit independent boundaries as the editor.
    for stage, anchor in (('propose', 'propose'), ('apply', 'apply.implementation'), ('archive', 'archive')):
        slot = {'id': 'custom.' + stage + '-before', 'kind': 'slot', 'stage': 'custom',
                'independent': True, 'name': stage, 'before': anchor, 'allow_code_writes': stage != 'archive'}
        workflow['steps'].insert(next(i for i, step in enumerate(workflow['steps']) if step['id'] == anchor), slot)
    source = {'entry': 'SKILL.md', 'files': {'SKILL.md': 'Return the requested named result.'}}
    plugin = {'id': 'custom', 'name': 'Custom', 'version': '1',
              'source': {'kind': 'package', 'ref': digest(source), **source},
              'slots': ['custom.apply-before'],
              'inputs': {'type': 'object', 'properties': {'spec': STRING}, 'required': ['spec'], 'additionalProperties': False},
              'outputs': output_schema(),
              'adapter': {'kind': 'agent-receipt', 'version': 2, 'require_artifacts': False},
              'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False},
              'permissions': {'read_project': True, 'write_project': False, 'network': False}}
    binding = {'id': 'check', 'plugin_id': 'custom', 'slot': 'custom.apply-before', 'scope': 'team',
               'required': required, 'parameters': {}, 'inputs': {'spec': {'context': 'spec'}}}
    bundle = {'schema_version': 1, 'project_id': 'demo', 'revision': 1, 'workflow': workflow,
              'plugins': [plugin], 'bindings': [binding]}
    bundle['digest'] = digest(bundle)
    return bundle


def reseal(bundle):
    bundle['digest'] = digest({k: v for k, v in bundle.items() if k != 'digest'})
    return bundle
