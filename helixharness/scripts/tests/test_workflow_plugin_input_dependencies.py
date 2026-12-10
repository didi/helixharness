"""Core artifacts become input dependencies only after their producer stage."""
import tempfile
import unittest
from pathlib import Path

from workflow_plugins.contract import PluginError, validate_bundle
from workflow_plugins.runtime import context_value, resolve_inputs
from workflow_plugin_fixtures import fixture_bundle, reseal


class InputDependencyTests(unittest.TestCase):
    def test_custom_file_and_directory_pass_paths_and_bind_content(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            (repo / 'source').mkdir()
            (repo / 'source/input.bin').write_bytes(b'\x00binary input')
            bundle = fixture_bundle()
            binding = bundle['bindings'][0]
            for kind, target in [('file_path', 'source/input.bin'), ('directory', 'source')]:
                with self.subTest(kind=kind):
                    binding['inputs'] = {'spec': {kind: target}}
                    validate_bundle(reseal(bundle))
                    inputs, before = resolve_inputs(repo, 'example', {'bundle': bundle}, binding)
                    self.assertEqual(inputs['spec'], str((repo / target).resolve()))
                    source = repo / 'source/input.bin'
                    original = source.read_bytes()
                    source.write_bytes(original + b'changed')
                    inputs_again, after = resolve_inputs(repo, 'example', {'bundle': bundle}, binding)
                    self.assertEqual(inputs, inputs_again)
                    self.assertNotEqual(before, after)
                    source.write_bytes(original)
            for kind, target in [('file_path', 'source'), ('directory', 'source/input.bin'),
                                 ('directory', 'missing'), ('file_path', '../outside')]:
                binding['inputs'] = {'spec': {kind: target}}
                with self.subTest(kind=kind, target=target), self.assertRaises(PluginError):
                    resolve_inputs(repo, 'example', {'bundle': bundle}, binding)

    def test_absolute_paths_outside_project_and_legacy_relative_paths(self):
        with tempfile.TemporaryDirectory() as project, tempfile.TemporaryDirectory(prefix='输入 ') as external:
            repo, folder = Path(project), Path(external).resolve()
            file = folder / '需求 文档.txt'
            file.write_text('explicit local input')
            bundle = fixture_bundle()
            binding = bundle['bindings'][0]
            for kind, path in [('file_path', file), ('directory', folder), ('file', file)]:
                binding['inputs'] = {'spec': {kind: str(path)}}
                validate_bundle(reseal(bundle))
                inputs, _ = resolve_inputs(repo, 'example', {'bundle': bundle}, binding)
                self.assertEqual(inputs['spec'], 'explicit local input' if kind == 'file' else str(path))
            for path in ['/tmp/../secret', '../secret', '/tmp/bad\nname']:
                binding['inputs'] = {'spec': {'file_path': path}}
                with self.assertRaises(PluginError):
                    validate_bundle(reseal(bundle))

    def test_future_core_artifacts_are_rejected(self):
        for context, slot, available in [
            ('spec', 'custom.propose-before', False), ('tasks', 'custom.propose-before', False),
            ('spec', 'custom.apply-before', True), ('tasks', 'custom.apply-before', True),
            ('verify_report', 'custom.apply-before', False),
            ('verify_report', 'custom.archive-before', True), ('code', 'custom.propose-before', True),
        ]:
            with self.subTest(context=context, slot=slot):
                bundle = fixture_bundle()
                plugin, binding = bundle['plugins'][0], bundle['bindings'][0]
                plugin['slots'] = [slot]
                binding['slot'] = slot
                binding['inputs'] = {'spec': {'context': context}}
                reseal(bundle)
                if available:
                    validate_bundle(bundle)
                else:
                    with self.assertRaisesRegex(PluginError, '尚未生成'):
                        validate_bundle(bundle)

    def test_report_reads_real_artifact_and_survives_archive_move(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            active = repo / 'docs/specs/active/example'
            active.mkdir(parents=True)
            report = active / 'verify-report.md'
            plugin = {'permissions': {'read_project': True}}
            with self.assertRaisesRegex(PluginError, 'context artifact missing'):
                context_value(repo, 'example', 'verify_report', plugin)
            report.write_text('Verified checks and review evidence.\n')
            self.assertEqual(context_value(repo, 'example', 'verify_report', plugin), report.read_text())
            completed = repo / 'docs/specs/completed/example'
            completed.parent.mkdir(parents=True)
            active.rename(completed)
            self.assertEqual(context_value(repo, 'example', 'verify_report', plugin),
                             (completed / 'verify-report.md').read_text())


if __name__ == '__main__':
    unittest.main()
