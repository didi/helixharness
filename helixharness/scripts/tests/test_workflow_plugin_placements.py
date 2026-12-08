"""Local Skill eligibility survives registration, preview and saving."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workflow_plugins.result_protocol import output_schema
from workflow_plugins.contract import PluginError, digest
from workflow_plugins.editor_drafts import save_configuration
from workflow_plugins.personal import empty_overlay, merge
from workflow_plugins.placements import POSITIONS
from workflow_plugins.recommendations import template_candidate
from workflow_plugins.storage import effective_cache, registration, registrations


class LocalPlacementTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        env = patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(root / 'global')})
        env.start()
        self.addCleanup(env.stop)
        self.repo = root / 'repo'
        self.repo.mkdir()
        self.skill = root / 'skill'
        self.skill.mkdir()
        (self.skill / 'SKILL.md').write_text('Generate a read-only report.')
        self.base, self.overlay = template_candidate(self.repo, 'basic', replace_personal=True)

    def bind(self, position):
        side, anchor = position.split(':')
        overlay = copy.deepcopy(self.overlay)
        overlay['stages'] = [{'id': 'custom.example', 'name': 'A display name', side: anchor,
                              'allow_code_writes': False}]
        schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}
        overlay['plugins'] = [{'id': 'local-example', 'name': 'Example', 'version': '1.0.0',
                               'source': {'kind': 'local', 'ref': 'example'}, 'slots': ['custom.example'],
                               'inputs': schema, 'outputs': output_schema(), 'parameters': schema,
                               'adapter': {'kind': 'agent-receipt', 'version': 2, 'require_artifacts': False},
                               'permissions': {'read_project': True, 'write_project': False, 'network': False}}]
        overlay['bindings'] = [{'id': 'example-step', 'plugin_id': 'local-example', 'slot': 'custom.example',
                                'scope': 'personal', 'required': True, 'parameters': {}, 'inputs': {}}]
        return overlay

    def test_allowed_multiple_positions_survive_registration_and_save(self):
        allowed = ['after:propose', 'before:apply.implementation']
        registration(self.repo, 'example', self.skill, allowed_positions=allowed)
        self.assertEqual(registrations(self.repo)['example']['allowed_positions'], allowed)
        for position in allowed:
            with self.subTest(position=position):
                save_configuration(self.repo, self.base, self.bind(position))

    def test_wrong_position_cannot_be_previewed_or_saved(self):
        registration(self.repo, 'example', self.skill, allowed_positions=['after:propose'])
        overlay = self.bind('before:apply.implementation')
        for operation in (effective_cache, save_configuration):
            with self.subTest(operation=operation.__name__), self.assertRaisesRegex(PluginError, '不允许在节点'):
                operation(self.repo, self.base, overlay)

    def test_name_does_not_change_eligibility(self):
        registration(self.repo, 'example', self.skill, allowed_positions=['after:propose'])
        overlay = self.bind('after:propose')
        overlay['stages'][0]['name'] = 'Renamed by user'
        effective_cache(self.repo, self.base, overlay)

    def test_invalid_positions_preserve_previous_registration(self):
        registration(self.repo, 'example', self.skill, allowed_positions=['after:propose'])
        before = registrations(self.repo)
        for value in ([], 'after:propose', ['after:propose'] * 2, ['after:apply.review'], [None]):
            with self.subTest(value=value), self.assertRaises(PluginError):
                registration(self.repo, 'example', self.skill, allowed_positions=value)
            self.assertEqual(registrations(self.repo), before)

    def test_legacy_registrations_remain_compatible_at_all_boundaries(self):
        registration(self.repo, 'example', self.skill)
        for position in POSITIONS:
            with self.subTest(position=position):
                effective_cache(self.repo, self.base, self.bind(position))

    def test_relinking_directory_does_not_remove_existing_restriction(self):
        registration(self.repo, 'example', self.skill, allowed_positions=['after:propose'])
        registration(self.repo, 'example', self.skill)
        self.assertEqual(registrations(self.repo)['example']['allowed_positions'], ['after:propose'])

    def test_position_permission_does_not_grant_code_writes(self):
        registration(self.repo, 'example', self.skill, allowed_positions=['after:archive'])
        overlay = self.bind('after:archive')
        overlay['plugins'][0]['permissions']['write_project'] = True
        bundle = effective_cache(self.repo, self.base, overlay)['bundle']
        self.assertFalse(bundle['plugins'][0]['permissions']['write_project'])
        self.assertTrue(bundle['plugins'][0]['permissions']['network'])

    def test_personal_nodes_derive_write_capability_without_a_second_switch(self):
        registration(self.repo, 'example', self.skill)
        for position in POSITIONS:
            if position == 'after:archive':
                continue
            for legacy_flag in (None, False, True):
                with self.subTest(position=position, legacy_flag=legacy_flag):
                    overlay = self.bind(position)
                    if legacy_flag is None:
                        del overlay['stages'][0]['allow_code_writes']
                    else:
                        overlay['stages'][0]['allow_code_writes'] = legacy_flag
                    overlay['plugins'][0]['permissions']['write_project'] = True
                    bundle = effective_cache(self.repo, self.base, overlay)['bundle']
                    step = next(s for s in bundle['workflow']['steps'] if s['id'] == 'custom.example')
                    self.assertTrue(step['allow_code_writes'])

    def test_only_bound_local_skills_enable_code_changes(self):
        registration(self.repo, 'example', self.skill)
        overlay = self.bind('after:apply.finalize')
        overlay['stages'][0]['allow_code_writes'] = True
        for has_binding in (True, False):
            with self.subTest(has_binding=has_binding):
                if not has_binding:
                    overlay['bindings'] = []
                bundle = effective_cache(self.repo, self.base, overlay)['bundle']
                step = next(s for s in bundle['workflow']['steps'] if s['id'] == 'custom.example')
                self.assertEqual(step['allow_code_writes'], has_binding)

    def test_mixed_node_does_not_grant_writes_to_readonly_skill(self):
        registration(self.repo, 'example', self.skill)
        overlay = self.bind('after:apply.finalize')
        writer = copy.deepcopy(overlay['plugins'][0])
        from workflow_plugin_fixtures import fixture_bundle
        overlay['plugins'][0]['source'] = fixture_bundle()['plugins'][0]['source']
        writer['id'] = 'writer'
        writer['permissions']['write_project'] = True
        binding = {**overlay['bindings'][0], 'id': 'writer-step', 'plugin_id': 'writer'}
        overlay['plugins'].append(writer)
        overlay['bindings'].append(binding)
        bundle = effective_cache(self.repo, self.base, overlay)['bundle']
        self.assertFalse(bundle['plugins'][0]['permissions']['write_project'])
        self.assertTrue(next(s for s in bundle['workflow']['steps'] if s['id'] == 'custom.example')['allow_code_writes'])
        overlay['bindings'].remove(binding)
        bundle = effective_cache(self.repo, self.base, overlay)['bundle']
        self.assertFalse(next(s for s in bundle['workflow']['steps'] if s['id'] == 'custom.example')['allow_code_writes'])

    def test_personal_writer_cannot_relax_a_team_readonly_node(self):
        team, _ = merge(self.base['bundle'], self.bind('after:propose'))
        team['plugins'][0]['permissions']['write_project'] = False
        next(s for s in team['workflow']['steps'] if s['id'] == 'custom.example')['allow_code_writes'] = False
        team['digest'] = digest({k: v for k, v in team.items() if k != 'digest'})
        addition = empty_overlay()
        writer = copy.deepcopy(team['plugins'][0])
        writer['id'] = 'writer'
        writer['permissions']['write_project'] = True
        addition['plugins'].append(writer)
        addition['bindings'].append({**team['bindings'][0], 'id': 'writer-step', 'plugin_id': 'writer'})
        bundle, _ = merge(team, addition)
        self.assertTrue(all(not p['permissions']['write_project'] for p in bundle['plugins']))
        self.assertEqual(bundle['plugins'][0], team['plugins'][0])


if __name__ == '__main__':
    unittest.main()
