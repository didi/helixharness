"""Exercise the local editor HTTP API and the public Router/CLI on a new Git repo."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

import test_workflow
from workflow_plugins.execution_view import feature_view
from workflow_plugins.placements import POSITIONS
from workflow_plugins.result_protocol import output_schema
from workflow_plugins.local_config import make_server
from workflow_plugins.storage import feature_state
from workflow_router import route
from workflow_plugin_fixtures import fixture_bundle


class WorkflowPluginLifecycleTests(unittest.TestCase):
    def test_private_state_respects_existing_gitignore(self):
        from workflow_plugins.storage import private_root

        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '--quiet', str(repo)], check=True)
            exclude = repo / '.git/info/exclude'
            original = exclude.read_bytes() if exclude.exists() else None
            with patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(repo / 'personal-settings')}):
                (repo / '.gitignore').write_text('.helixharness/\n')
                self.assertTrue(private_root(repo, create=True).is_dir())
                self.assertEqual(exclude.read_bytes() if exclude.exists() else None, original)
                # With no ignore rule, the controller must still protect untracked state.
                (repo / '.gitignore').write_text('')
                private_root(repo, create=True)
                self.assertIn('/.helixharness/workflow-plugins/', exclude.read_text().splitlines())
                saved = exclude.read_bytes()
                private_root(repo, create=True)
                self.assertEqual(exclude.read_bytes(), saved)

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


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.core = test_workflow.LiteWorkflowCliTest()
        self.core.setUp()
        self.addCleanup(self.core.tearDown)
        self.repo = self.core.repo
        self.feature = self.core.feature
        self.skill = self.repo.parent / 'sample skill'
        self.skill.mkdir()
        (self.skill / 'SKILL.md').write_text('Run verify.py from the resource directory against the project.')
        (self.skill / 'verify.py').write_text(
            "from pathlib import Path\nassert Path('sample.txt').read_text() == '42'\nprint('sample equals 42')\n")
        (self.repo / 'sample.txt').write_text('42')
        home = self.repo.parent / 'workflow settings'
        env = patch.dict(os.environ, {'HELIXHARNESS_WORKFLOW_HOME': str(home)})
        env.start()
        self.addCleanup(env.stop)
        self.server = make_server(self.repo)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def api(self, path, body=None):
        origin = f'http://127.0.0.1:{self.server.server_port}'
        req = Request(origin + '/api/' + path, data=json.dumps(body).encode() if body is not None else None,
                      headers={'Origin': origin, 'Content-Type': 'application/json',
                               'X-HelixHarness-Token': self.server.session_token})
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    def test_local_configuration_only(self):
        state = self.api('state')
        self.assertEqual([t['id'] for t in state['official_templates']], ['basic'])
        self.assertIn('acceptance-check', [p['id'] for p in state['bundled_plugin_installations']])
        for path in ('platform-catalog', 'platform-settings', 'platform-presentation', 'catalog-download',
                     'catalog-use', 'catalog-workflow', 'recommendations', 'catalog', 'bind', 'sync'):
            with self.subTest(path=path), self.assertRaises(HTTPError) as error:
                self.api(path, {})
            with error.exception as response:
                self.assertIn('unknown local route', response.read().decode())

    def test_six_boundaries(self):
        self.api('register', {'id': 'sample', 'path': str(self.skill)})
        state = self.api('state')
        draft = self.api('template', {'template_id': 'basic', 'replace_personal': True,
                                      'state_revision': state['state_revision']})
        overlay = draft['overlay']
        schema = {'type': 'object', 'properties': {}, 'additionalProperties': False}
        for index, position in enumerate(POSITIONS):
            side, core = position.split(':')
            slot = 'custom.sample-' + str(index)
            pid = 'sample-' + str(index)
            overlay['stages'].append({'id': slot, 'name': position, side: core})
            overlay['plugins'].append({
                'id': pid, 'name': position, 'source': {'kind': 'local', 'ref': 'sample'}, 'slots': [slot],
                'version': '1', 'inputs': schema, 'outputs': output_schema(), 'parameters': schema,
                'permissions': {'read_project': True, 'write_project': False, 'network': False},
                'adapter': {'kind': 'agent-receipt', 'version': 2, 'require_artifacts': False}})
            overlay['bindings'].append({'id': pid, 'plugin_id': pid, 'slot': slot, 'scope': 'personal',
                                        'required': True, 'inputs': {}, 'parameters': {}})
        self.api('save', {'draft_id': draft['draft_id'], 'state_revision': draft['state_revision'], 'overlay': overlay})
        sibling = self.repo.parent / 'linked checkout'
        subprocess.run(['git', '-C', str(self.repo), 'worktree', 'add', '--quiet', '--detach', str(sibling)],
                       check=True)
        from workflow_plugins.local_config import state
        sibling_state = state(sibling)
        self.assertEqual(len(sibling_state['bundle']['bindings']), 6, sibling_state.get('error'))
        code, selected = route(sibling, command='propose', arguments='sibling implement')
        self.assertEqual((code, selected['plugin_execution']), (0, 'enabled'))
        self.assertFalse((self.repo / '.helixharness/workflow-plugins/features/sibling').exists())
        self.exercise_workflow()

    def test_native_routes_ignore_settings_changes_after_propose(self):
        from workflow_plugins.execution_policy import native_path, policy_path, policy_view, set_policy

        original = self.feature
        set_policy(self.repo, 'native', None, policy_view(self.repo)['state_revision'])
        code, proposed = route(self.repo, command='propose', arguments=original + ' sample change')
        self.assertEqual((code, proposed.get('plugin_execution')), (0, 'native'))
        self.assertTrue(native_path(self.repo, original).exists())
        policy_path(self.repo).unlink()
        default = 'checkout-default'
        code, proposed = route(self.repo, command='propose', arguments=default + ' sample change')
        self.assertEqual((code, proposed.get('plugin_execution')), (0, 'native'))
        self.assertFalse(native_path(self.repo, default).exists())

        # A later setting is deliberately unreadable. Both active features keep
        # their native path, including one started with no configured profile.
        policy_path(self.repo).write_text('invalid settings')
        for feature in (original, default):
            with self.subTest(feature=feature):
                self.core.feature = feature
                self.core.write_spec(status='ready')
                self.core.write_tasks(status='ready', rows='| T-01 | First | AC-01 | — | pending |')
                code, result = route(self.repo, command='apply', arguments=feature)
                self.assertEqual((code, result.get('plugin_execution')), (0, 'native'), result)
                self.core.write_spec(status='implemented')
                self.core.write_tasks(status='completed', rows='| T-01 | First | AC-01 | — | completed |')
                self.core.write_evidence()
                code, result = route(self.repo, command='archive', arguments=feature)
                self.assertEqual((code, result.get('plugin_execution')), (0, 'native'), result)
                self.core_command('archive-preflight', '--feature', feature)

    def prepare_post_apply_writer(self):
        state = self.api('state')
        draft = self.api('template', {'template_id': 'basic', 'replace_personal': True,
                                      'state_revision': state['state_revision']})
        bundle = fixture_bundle()
        plugin, binding = bundle['plugins'][0], bundle['bindings'][0]
        slot = 'custom.writer'
        plugin['slots'] = [slot]
        plugin['permissions']['write_project'] = True
        binding.update(slot=slot, scope='personal')
        overlay = draft['overlay']
        overlay.update(plugins=[plugin], bindings=[binding],
                       stages=[{'id': slot, 'name': 'Post-Apply writer', 'after': 'apply.finalize'}])
        self.api('save', {'draft_id': draft['draft_id'], 'state_revision': draft['state_revision'], 'overlay': overlay})
        code, selected = route(self.repo, command='propose', arguments=self.feature + ' implement')
        self.assertEqual(code, 0, selected)
        self.core.write_spec(status='implemented', body='Return the number in sample.txt.')
        self.core.write_tasks(status='completed', rows='| T-01 | Read sample | AC-01 | — | completed |')
        self.core.write_evidence()
        args = ('after-core', '--core', 'apply.finalize', '--host', 'codex')
        handoff = self.cli(*args)
        request = json.loads(Path(handoff['request_file']).read_text())
        (self.repo / 'independent-example.txt').write_text('example')
        result = json.loads(Path(request['result_template_file']).read_text())
        result.update(execution_status='completed', check='pass', summary='Added the example.')
        path = Path(request['result_file'])
        path.write_text(json.dumps(result))
        self.assertEqual(self.cli('submit-result', '--binding', handoff['binding_id'], '--attempt',
                                  handoff['attempt_id'], '--request-id', handoff['request_id'],
                                  '--file', str(path))['status'], 'passed')
        return args

    def test_post_apply_writer_assesses_impact_before_requesting_review(self):
        args = self.prepare_post_apply_writer()
        self.assertEqual(self.cli(*args)['action'], 'assess_relevance')
        self.core.assess_impact([])
        self.assertEqual(self.cli(*args)['action'], 'revalidate_core')
        self.core.assess_impact(['independent-example.txt'])
        self.assertTrue(self.cli(*args)['ready'])
        self.core_command('archive-preflight', '--feature', self.feature)
        (self.repo / 'sample.txt').write_text('0')
        self.assertEqual(self.cli('revalidation-status')['action'], 'assess_relevance')
        self.core.assess_impact(['independent-example.txt'])
        self.assertEqual(self.cli('revalidation-status')['action'], 'revalidate_core')

        verify = ('verification-run', '--command-json', json.dumps(
            [sys.executable, '-c', "from pathlib import Path; assert int(Path('sample.txt').read_text()) == 42"]))
        self.assertNotEqual(self.cli(*verify, expected=2)['exit_code'], 0)
        (self.repo / 'sample.txt').write_text('042')
        self.assertEqual(self.cli(*verify)['exit_code'], 0)
        self.assertEqual(self.cli('revalidation-status')['action'], 'revalidate_core')
        self.core.write_evidence(body='Both fixture review axes approved the numeric representation change.')
        self.assertTrue(self.cli('revalidation-status')['ready'])

    def test_archived_unrelated_writer_keeps_original_review_status(self):
        args = self.prepare_post_apply_writer()
        self.core.assess_impact(['independent-example.txt'])
        self.assertTrue(self.cli(*args)['ready'])
        self.core_command('archive-preflight', '--feature', self.feature)
        review = self.repo / '.helixharness/workflow' / self.feature / 'review-state.json'
        original_review = review.read_bytes()
        self.finalize_archive()
        self.assertEqual(self.cli('revalidation-status'),
                         {'ready': True, 'revalidation': 'no_review_impact'})
        self.assertEqual(review.read_bytes(), original_review)
        self.assertTrue(self.cli('after-core', '--core', 'archive', '--host', 'codex')['ready'])
        (self.repo / 'sample.txt').write_text('0')
        self.assertEqual(self.cli('revalidation-status')['action'], 'revalidate_core')

    def test_bundled_check_failure_retry_and_manual_trigger(self):
        state = self.api('state')
        draft = self.api('template', {'template_id': 'basic', 'replace_personal': True,
                                      'state_revision': state['state_revision']})
        plugin = draft['bundled_plugin_installations'][0]['plugin']
        slot = 'custom.acceptance'
        binding = {'id': 'criteria', 'plugin_id': plugin['id'], 'slot': slot, 'scope': 'personal',
                   'required': True, 'inputs': {'spec': {'context': 'spec'}}, 'parameters': {}}
        manual = {**binding, 'id': 'manual-check', 'required': False, 'trigger': 'manual'}
        overlay = draft['overlay']
        overlay.update(plugins=[plugin], bindings=[binding, manual],
                       stages=[{'id': slot, 'name': 'Review criteria', 'after': 'propose'}])
        self.api('save', {'draft_id': draft['draft_id'], 'state_revision': draft['state_revision'], 'overlay': overlay})
        code, selected = route(self.repo, command='propose', arguments=self.feature + ' implement')
        self.assertEqual(code, 0, selected)
        self.core.write_spec(status='ready', body='Return a total.\n')
        self.core.write_tasks(status='ready', rows='| T-01 | Add multiplication | AC-01 | — | pending |')
        args = ('after-core', '--core', 'propose', '--host', 'codex')
        first = self.cli(*args)

        def review(handoff):
            request = json.loads(Path(handoff['request_file']).read_text(encoding='utf-8'))
            self.assertIn('acceptance criteri', Path(request['entry_file']).read_text().lower())
            inputs = json.loads(Path(request['inputs_file']).read_text(encoding='utf-8'))
            spec = inputs['spec']
            # The fixture's acceptance criterion has one deterministic observable result.
            passed = 'returns 42 for input 6 times 7' in spec
            result = json.loads(Path(request['result_template_file']).read_text(encoding='utf-8'))
            result.update(execution_status='completed', check='pass' if passed else 'fail',
                          summary='Expected output present.' if passed else 'Missing expected output.')
            path = Path(request['result_file'])
            path.write_text(json.dumps(result), encoding='utf-8')
            return self.cli('submit-result', '--binding', handoff['binding_id'], '--attempt', handoff['attempt_id'],
                            '--request-id', handoff['request_id'], '--file', str(path))['status']

        self.assertEqual(review(first), 'failed')
        self.assertFalse(self.cli(*args, expected=2)['ready'])
        self.core.write_spec(status='ready', body='The service returns 42 for input 6 times 7.\n')
        second = self.cli(*args, '--retry', binding['id'])
        self.assertNotEqual(second['attempt_id'], first['attempt_id'])
        self.assertEqual(review(second), 'passed')
        self.assertTrue(self.cli(*args)['ready'])
        before = feature_view(self.repo, self.feature)
        checks = {node['id']: node for node in before['nodes'] if node['kind'] == 'plugin'}
        self.assertEqual([a['status'] for a in checks['criteria']['attempts']], ['failed', 'passed'])
        self.assertEqual(checks['manual-check']['status'], 'not_triggered')
        self.assertEqual(review(self.cli('run-plugin', '--binding', 'manual-check', '--host', 'qoder')), 'passed')

    def cli(self, command, *args, expected=0):
        path = Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'
        result = subprocess.run([sys.executable, str(path), '--repo-root', str(self.repo), command,
                                 '--feature', self.feature, *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def execute(self, side, core, host):
        args = (side + '-core', '--core', core, '--host', host)
        handoff = self.cli(*args)
        self.assertEqual(handoff.get('action'), 'execute_skill', handoff)
        self.assertEqual(self.cli(*args)['request_id'], handoff['request_id'])
        request = json.loads(Path(handoff['request_file']).read_text(encoding='utf-8'))
        execution_request = Path(handoff['request_file']).with_name('request.json')
        self.assertEqual(json.loads(execution_request.read_text(encoding='utf-8'))['host'], host)
        self.assertEqual(Path(request['repo_root']).resolve(), self.repo.resolve())
        self.assertIn('verify.py', Path(request['entry_file']).read_text())
        checked = subprocess.run([sys.executable, str(Path(request['resource_root']) / 'verify.py')],
                                 cwd=request['repo_root'], capture_output=True, text=True, check=True)
        result = json.loads(Path(request['result_template_file']).read_text(encoding='utf-8'))
        result.update(execution_status='completed', check='pass', summary=checked.stdout.strip())
        path = Path(request['result_file'])
        path.write_text(json.dumps(result), encoding='utf-8')
        receipt = self.cli('submit-result', '--binding', handoff['binding_id'], '--attempt', handoff['attempt_id'],
                           '--request-id', handoff['request_id'], '--file', str(path))
        self.assertEqual(receipt['status'], 'passed', receipt)
        self.assertTrue(self.cli(*args)['ready'])

    def core_command(self, *args):
        result = self.core.run_cli(*args, check=False)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def exercise_workflow(self, host=None):
        code, selected = route(self.repo, command='propose', arguments=self.feature + ' implement')
        self.assertEqual(code, 0, selected)
        self.assertEqual(selected['plugin_execution'], 'enabled')
        guidance = self.cli('next-steps', '--host', 'antigravity')['guidance']
        self.assertEqual(guidance['primary']['command'], '/helix-propose ' + self.feature)
        self.execute('before', 'propose', host or 'codex')
        self.core.write_spec(status='ready')
        self.core.write_tasks(status='ready', rows='| T-01 | Check sample | AC-01 | — | pending |')
        self.execute('after', 'propose', host or 'claude-code')
        self.execute('before', 'apply.implementation', host or 'cursor')
        self.core_command('bind-apply', '--feature', self.feature)
        self.core.write_spec(status='implemented')
        tasks = self.core.feature_dir / 'tasks.md'
        tasks.write_text(tasks.read_text().replace('status: ready', 'status: completed').replace('| pending |', '| completed |'))
        self.core.write_evidence()
        self.execute('after', 'apply.finalize', host or 'opencode')
        self.execute('before', 'archive', host or 'qoder')
        self.core_command('archive-preflight', '--feature', self.feature)
        self.finalize_archive()
        self.execute('after', 'archive', host or 'antigravity')
        view = feature_view(self.repo, self.feature)
        self.assertEqual(view['status'], 'archived')
        plugins = [node for node in view['nodes'] if node['kind'] == 'plugin']
        self.assertEqual(len(plugins), 6)
        for node in plugins:
            self.assertEqual(node['status'], 'passed', node)
            self.assertEqual(len(node['attempts']), 1, node)
            self.assertEqual(node['check'], 'pass', node)

    def finalize_archive(self):
        self.core_command('authorize-knowledge', '--feature', self.feature, '--paths-json', '[]')
        for name, before, after in [('spec.md', 'status: implemented', 'status: completed'),
                                    ('verify-report.md', 'archive: pending', 'archive: completed')]:
            path = self.core.feature_dir / name
            path.write_text(path.read_text().replace(before, after))
        self.core_command('finalize-preflight', '--feature', self.feature)
        completed = self.repo / 'docs/specs/completed' / self.feature
        completed.parent.mkdir(parents=True, exist_ok=True)
        self.core.feature_dir.rename(completed)


    @unittest.skipUnless(os.environ.get('HELIXHARNESS_BROWSER_E2E') == '1', 'opt-in Chromium integration')
    def test_editor_saves_runs_and_displays_every_boundary(self):
        from playwright.sync_api import expect, sync_playwright
        from workflow_plugins.editor_controls import EditorControls

        self.server.editor_controls = EditorControls(self.server, self.repo.parent / 'editor')
        errors, external = [], []
        origin = f'http://127.0.0.1:{self.server.server_port}/'
        with sync_playwright() as driver:
            browser = driver.chromium.launch(executable_path=os.environ.get('HELIXHARNESS_TEST_CHROMIUM'))
            page = browser.new_page()
            page.set_default_timeout(8000)
            page.on('pageerror', lambda error: errors.append(str(error)))
            def local_only(request):
                if request.request.url.startswith(origin):
                    request.continue_()
                else:
                    external.append(request.request.url.split('/')[2])
                    request.abort()
            page.route('**/*', local_only)
            page.goto(self.server.local_url)
            page.locator('#executionsNav').click()
            expect(page.locator('#executionsView')).to_be_visible()
            page.locator('#flowNav').click()
            expect(page.locator('[data-official-apply]')).to_have_count(1)
            page.locator('#libraryNav').click()
            expect(page.locator('#library')).to_contain_text('验收标准检查')
            page.locator('#registerBtn').click()
            page.locator('#registerId').fill('sample')
            page.locator('#registerPath').fill(str(self.skill))
            positions = page.locator('#registerPositions input')
            self.assertEqual(positions.count(), 6)
            for checkbox in positions.all():
                checkbox.check()
            page.locator('#registerForm button[type=submit]').click()
            expect(page.locator('#register')).not_to_be_visible()
            page.locator('#flowNav').click()
            page.locator('#newWorkflow').click()
            page.locator('#newWorkflowScope').select_option('project')
            page.locator('#newWorkflowRepo').fill(str(self.repo))
            page.locator('#newWorkflowName').fill('Local checks')
            page.locator('#newWorkflowForm button[type=submit]').click()
            expect(page.locator('#flow [data-stage]')).to_have_count(6)
            for position in POSITIONS:
                page.locator(f'[data-stage="{position}"]').click()
                page.locator('#stageName').fill(position)
                page.locator('#stagePlugin').select_option('sample')
                page.locator('#addConfirm').click()
                page.locator('#confirmAddition').click()
                expect(page.locator('#additionDialog')).not_to_be_visible()
            expect(page.locator('#flow [data-select]')).to_have_count(6)
            page.locator('#saveBtn').click()
            expect(page.locator('#saveSummary')).to_contain_text('6 个插件')
            page.locator('#saveConfirm').click()
            expect(page.locator('#saveDialog')).not_to_be_visible()
            page.reload()
            expect(page.locator('#myWorkflows')).to_contain_text('Local checks')
            page.locator('[data-profile-check]').first.click()
            selector = page.locator('#workflowTrialHost')
            copy_button = page.locator('#copyWorkflowTrial')
            expect(selector).to_be_visible()
            expect(copy_button).to_be_disabled()
            page.context.grant_permissions(['clipboard-read', 'clipboard-write'], origin=origin.rstrip('/'))
            page.locator('#workflowTrialHost').select_option('codex')
            page.locator('#workflowTrialPreview summary').click()
            from workflow_plugins.adapters import HOSTS
            self.assertEqual(set(selector.locator('option').evaluate_all(
                "options => options.map(option => option.value).filter(Boolean)")), set(HOSTS))
            for host in HOSTS:
                selector.select_option(host)
                prompt = page.locator('#workflowTrialPrompt').inner_text()
                command = next(line for line in prompt.splitlines() if line.endswith(' --loop'))
                entry, feature, requirement, loop = command.rsplit(' ', 3)
                if host == 'qoder':
                    self.assertEqual(entry, '调用 HelixHarness 的 helix:propose Skill，传入参数：')
                else:
                    self.assertEqual(entry, '/helix-propose' if host in ('cursor', 'antigravity') else '/helix:propose')
                self.assertRegex(feature, r'^workflow-check-\d{8}-\d{6}$')
                self.assertEqual(requirement, feature + '-requirement.md')
                copy_button.click()
                expect(copy_button).to_have_text('已复制，可粘贴到 AI 对话')
                self.assertEqual(page.evaluate('navigator.clipboard.readText()'), prompt)
            page.locator('#workflowCheckDialog button[data-close]').last.click()
            self.exercise_workflow(host='antigravity')
            page.locator('#executionsNav').click()
            expect(page.locator('#executionRuns')).to_contain_text(self.feature)
            expect(page.locator('#executionDetail .is-plugin .execution-passed')).to_have_count(6)
            expect(page.locator('#executionDetail .is-plugin .check-pass')).to_have_count(6)
            page.locator('#preferencesNav').click()
            expect(page.locator('#preferencesView')).to_be_visible()
            self.assertEqual(errors, [])
            self.assertEqual(external, [])
            browser.close()
