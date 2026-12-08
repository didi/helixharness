"""Adding a plugin is validated without persisting a partially configured node."""
import copy
import unittest

import test_workflow_plugin_placements as fixtures
from workflow_plugins.contract import PluginError
from workflow_plugins.editor_drafts import EditorDrafts, save_configuration
from workflow_plugins.storage import registration


class AdditionTests(unittest.TestCase):
    setUp = fixtures.LocalPlacementTests.setUp
    bind = fixtures.LocalPlacementTests.bind

    def candidate(self):
        registration(self.repo, 'example', self.skill)
        save_configuration(self.repo, self.base, self.overlay)
        overlay = self.bind('before:apply.implementation')
        return {'overlay': overlay, 'validate_binding': 'example-step'}

    def files(self):
        return {str(p.relative_to(self.repo)): p.read_bytes() for p in self.repo.rglob('*') if p.is_file()}

    def test_retired_output_modes_rejected_without_saved_node(self):
        body = self.candidate()
        before = self.files()
        for adapter in (None, {'outputs': {'report': {'source': 'response', 'format': 'text'}}},
                        {'kind': 'agent-receipt', 'version': 1, 'category': 'check'}):
            plugin = body['overlay']['plugins'][0]
            plugin.pop('adapter', None)
            if adapter is not None:
                plugin['adapter'] = adapter
            with self.assertRaisesRegex(PluginError, '旧插件输出协议已移除'):
                EditorDrafts(self.repo).preview(body)
            self.assertEqual(self.files(), before)

    def test_complete_addition_preview_does_not_persist_stage_or_binding(self):
        body = self.candidate()
        body['overlay']['bindings'][0]['core_context'] = {'artifacts': ['apply']}
        before = self.files()
        result = EditorDrafts(self.repo).preview(body)
        self.assertEqual(result['bundle']['bindings'][0]['core_context'], {'artifacts': ['apply']})
        self.assertEqual(self.files(), before)

    def test_unified_required_and_optional_artifacts_preview_without_writes(self):
        for required in (True, False):
            for artifacts in (True, False):
                body = self.candidate()
                body['overlay']['plugins'][0]['adapter']['require_artifacts'] = artifacts
                body['overlay']['bindings'][0]['required'] = required
                before = self.files()
                EditorDrafts(self.repo).preview(body)
                self.assertEqual(self.files(), before)

    def test_missing_input_and_incompatible_edge_cannot_be_added(self):
        body = self.candidate()
        plugin = body['overlay']['plugins'][0]
        plugin['inputs'] = {'type': 'object', 'properties': {'design': {'type': 'boolean'}},
                            'required': ['design'], 'additionalProperties': False}
        with self.assertRaisesRegex(PluginError, 'missing/unknown input binding'):
            EditorDrafts(self.repo).preview(body)
        producer = copy.deepcopy(plugin)
        producer['id'] = 'producer'
        producer['inputs'] = {'type': 'object', 'properties': {}, 'additionalProperties': False}
        body['overlay']['plugins'].append(producer)
        binding = body['overlay']['bindings'][0]
        binding['inputs'] = {'design': {'artifact': 'producer.summary'}}
        body['overlay']['bindings'].insert(0, {**binding, 'id': 'producer', 'plugin_id': 'producer', 'inputs': {}})
        with self.assertRaisesRegex(PluginError, 'schema incompatible'):
            EditorDrafts(self.repo).preview(body)

    def test_missing_target_cannot_skip_readiness_validation(self):
        body = self.candidate()
        body['validate_binding'] = 'missing'
        with self.assertRaisesRegex(PluginError, '要添加的个人插件'):
            EditorDrafts(self.repo).preview(body)


if __name__ == '__main__':
    unittest.main()
