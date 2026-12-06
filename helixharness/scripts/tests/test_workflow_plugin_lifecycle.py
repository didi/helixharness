"""Exercise the local editor HTTP API and the public Router/CLI on a new Git repo."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from workflow_plugins.local_config import make_server
from workflow_plugins.storage import feature_state
from workflow_router import route
from workflow_plugin_fixtures import fixture_bundle


class WorkflowPluginLifecycleTests(unittest.TestCase):
    def test_retired_template_can_refresh_existing_profiles_but_cannot_create_one(self):
        from workflow_plugins.contract import PluginError
        from workflow_plugins.recommendations import official_base, template_candidate
        binding = {'kind': 'official', 'template_id': 'acceptance-review', 'project_id': 'official-acceptance-review'}
        self.assertEqual(official_base(binding)['project_id'], binding['project_id'])
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(PluginError, 'unknown official template'):
            template_candidate(Path(directory), 'acceptance-review', replace_personal=True)

    def test_configured_directories_work_without_a_user_profile(self):
        from workflow_plugins.editor_service import runtime_root
        from workflow_plugins.scopes import global_root
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            overrides = {'HELIXHARNESS_WORKFLOW_HOME': str(base / 'settings'),
                         'HELIXHARNESS_EDITOR_RUNTIME_DIR': str(base / 'editor')}
            with patch.dict(os.environ, overrides), patch.object(Path, 'home', side_effect=RuntimeError):
                self.assertEqual(global_root(), base / 'settings')
                self.assertEqual(runtime_root(), base / 'editor')

    @unittest.skipUnless(os.name == 'nt', 'Windows account profile')
    def test_scrubbed_windows_host_resolves_the_current_profile(self):
        from workflow_plugins.scopes import user_directory
        expected = (Path.home() / '.config/helixharness/workflows').resolve()
        with patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': ''}), patch.object(Path, 'home', side_effect=RuntimeError):
            self.assertEqual(user_directory('HELIXHARNESS_WORKFLOW_HOME', '.config/helixharness/workflows'), expected)

    def test_edit_freeze_submit_and_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'project'
            subprocess.run(['git', 'init', '--quiet', str(repo)], check=True)
            with patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(root / 'global')}):
                self.exercise_editor_and_lifecycle(repo)

    @unittest.skipUnless(os.name == 'nt', 'Win32 extended paths')
    def test_long_checkout_can_complete_first_skill_attempt(self):
        from workflow_plugins.storage import filesystem_path
        temp = Path(tempfile.gettempdir())
        # The fixture's cleanup must also be able to enumerate paths over MAX_PATH.
        with tempfile.TemporaryDirectory(dir=filesystem_path(temp)) as directory:
            root = temp / Path(directory).name
            repo = root / ('project-' + 'x' * 65) / ('素材 ' * 9 + 'workflow')
            repo.mkdir(parents=True)
            subprocess.run(['git', 'init', '--quiet', str(repo)], check=True)
            with patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(root / 'global')}):
                self.exercise_editor_and_lifecycle(repo)

    def test_registered_checkout_stays_visible_with_read_only_index(self):
        from workflow_plugins.execution_projects import execution_roots, register_execution_project
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'repo'
            repo.mkdir()
            with patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(root / 'global')}):
                register_execution_project(repo)
                with patch('workflow_plugins.execution_projects.write_json') as write:
                    register_execution_project(repo)
                    write.assert_not_called()
                self.assertIn(repo.resolve(), execution_roots(root / 'global')[0])

    def exercise_editor_and_lifecycle(self, repo):
        server = make_server(repo)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        origin = f'http://127.0.0.1:{server.server_port}'

        def api(path, data=None):
            payload = json.dumps(data).encode() if data is not None else None
            req = Request(origin + '/api/' + path, payload, headers={
                'Origin': origin, 'Content-Type': 'application/json',
                'X-HelixHarness-Token': server.session_token,
            })
            try:
                with urlopen(req, timeout=10) as response:
                    return json.load(response)
            except HTTPError as error:
                self.fail(f'{path}: {error.code} {error.read().decode("utf-8", "replace")}')

        try:
            state = api('state')
            self.assertEqual([template['id'] for template in state['official_templates']], ['basic'])
            draft = api('profile-new', {'source': 'template', 'source_id': 'basic', 'name': 'Check project inputs',
                                        'target': {'scope': 'project', 'repo_root': str(repo)},
                                        'state_revision': state['state_revision']})
            bundle = fixture_bundle()
            plugin, binding = bundle['plugins'][0], bundle['bindings'][0]
            plugin['slots'] = ['custom.propose-before']
            binding.update(slot='custom.propose-before', scope='personal', inputs={'spec': {'literal': 'sample'}})
            overlay = draft['overlay']
            overlay.update(plugins=[plugin], bindings=[binding], stages=[{
                'id': 'custom.propose-before', 'name': 'Check inputs', 'before': 'propose',
                'allow_code_writes': False,
            }])
            api('save', {'draft_id': draft['draft_id'], 'state_revision': draft['state_revision'], 'overlay': overlay})
            self.assertEqual(api('state')['execution_policy']['mode'], 'workflow')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

        code, selected = route(repo, command='propose', arguments='example implement')
        self.assertEqual(code, 0, selected)
        self.assertEqual(selected['plugin_execution'], 'enabled')
        self.assertTrue(Path(selected['workflow']).is_file())
        self.assertEqual(feature_state(repo, 'example')['bundle']['bindings'][0]['id'], 'check')

        def cli(*args):
            script = Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'
            run = subprocess.run([sys.executable, str(script), '--repo-root', str(repo), *args],
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            return json.loads(run.stdout)

        boundary = ('before-core', '--feature', 'example', '--core', 'propose', '--host', 'codex')
        handoff = cli(*boundary)
        self.assertEqual(handoff['action'], 'execute_skill', handoff)
        self.assertEqual(cli(*boundary)['request_id'], handoff['request_id'])
        request = json.loads(Path(handoff['request_file']).read_text())
        self.assertEqual(Path(request['entry_file']).read_text(), 'Return the requested named result.')
        result = json.loads(Path(request['result_template_file']).read_text())
        result.update(execution_status='completed', check='pass', summary='Read the sample input.')
        path = Path(request['result_file'])
        path.write_text(json.dumps(result))
        recorded = cli('submit-result', '--feature', 'example', '--binding', 'check',
                       '--attempt', handoff['attempt_id'], '--request-id', handoff['request_id'], '--file', str(path))
        self.assertEqual(recorded['status'], 'passed', recorded)
        self.assertTrue(cli(*boundary)['ready'])
        self.assertTrue(cli('archive-check', '--feature', 'example')['ready'])
        from workflow_plugins.execution_view import attempts
        plan = feature_state(repo, 'example', freeze=False)
        history = attempts(repo, '.helixharness/workflow-plugins/features/example', 'check', plan['bundle']['digest'])
        self.assertEqual([(item['status'], item['output_state']) for item in history], [('passed', 'recorded')])
