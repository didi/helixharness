"""Regression coverage for intake, isolation, review gating, and execution history."""
from pathlib import Path
import json
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from git_target import resolve_target_branch
from workflow_plugins.contract import PluginError
from workflow_plugins.execution_projects import execution_roots
from workflow_plugins.scopes import editor_home
from workflow_plugins.workbench import Workbench, git


class SimulatedCodex:
    """Produce controlled test fixtures at the runner boundary."""

    def run(self, root, command, prompt, thread_id, notify):
        feature = 'review-example'
        active = root / 'docs' / 'specs' / 'active' / feature
        if command == 'propose':
            active.mkdir(parents=True, exist_ok=True)
            (active / 'spec.md').write_text('# Updated' if '--revise' in prompt else '# Initial', encoding='utf-8')
        elif command == 'apply':
            child = root / 'repos' / 'backend' / 'docs' / 'specs' / 'active' / feature
            child.mkdir(parents=True, exist_ok=True)
            (child / 'verify-report.md').write_text('# Passed', encoding='utf-8')
        elif command == 'archive':
            completed = root / 'docs' / 'specs' / 'completed' / feature
            completed.parent.mkdir(parents=True, exist_ok=True)
            active.rename(completed)
        notify(thread_id='test-thread', message=command)
        return command


class WorkspaceWorkbenchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name).resolve()
        self.root = directory / 'workspace'
        self.home = directory / 'editor'
        self.root.mkdir()
        for repo in (self.root, self.root / 'repos' / 'backend', self.root / 'repos' / 'frontend'):
            repo.mkdir(parents=True, exist_ok=True)
            git(repo, 'init', '-q')
            git(repo, 'config', 'user.name', 'Test')
            git(repo, 'config', 'user.email', 'test@example.test')
            harness = repo / 'docs' / 'harness' / 'index.md'
            harness.parent.mkdir(parents=True, exist_ok=True)
            harness.write_text('# Harness', encoding='utf-8')
            git(repo, 'add', 'docs')
            git(repo, 'commit', '-qm', 'baseline')
        mapping = self.root / 'helixharness.workspace.yaml'
        mapping.write_text('repos:\n  backend:\n    path: ./repos/backend\n'
                           '  frontend:\n    path: ./repos/frontend\n', encoding='utf-8')
        git(self.root, 'add', 'helixharness.workspace.yaml', 'repos')
        git(self.root, 'commit', '-qm', 'registry')
        frontend = self.root / 'repos/frontend'
        frontend_base = git(frontend, 'rev-parse', 'HEAD')
        git(frontend, 'branch', '-M', 'development')
        git(frontend, 'update-ref', 'refs/remotes/origin/main', frontend_base)
        git(frontend, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
        self.workbench = Workbench(self.root, self.home, runner_factory=SimulatedCodex)

    def wait_for(self, state):
        for _ in range(200):
            job = self.workbench.view()['job']
            if not job['running']:
                self.assertEqual(job['state'], state, job['error'])
                return job
            time.sleep(.025)
        self.fail('stage did not finish')

    def action(self, job, action, **details):
        return self.workbench.action({'id': job['id'], 'action': action,
                                      'review_digest': job['review_digest'], **details})

    def test_feishu_intake_keeps_embedded_image_with_requirement(self):
        url = 'https://example.feishu.cn/docx/docExample'
        input_source = {'feature': 'review-example', 'feishu_url': url + '?from=share#section',
                        'repositories': ['backend']}
        actual_run = subprocess.run

        def lark_response(command, *args, **kwargs):
            if command[0] != 'lark-cli':
                return actual_run(command, *args, **kwargs)
            self.assertEqual(command[:2], ['lark-cli', 'docs'])
            self.assertEqual(command[-2:], ['--as', 'user'])
            if command[2] == '+fetch':
                self.assertIn(url, command)
                data = {'document': {'content': '# Demo\n\n![原型](https://feishu.cn/file/sampleImage)\n'}}
            else:
                self.assertEqual(command[2:5], ['+media-preview', '--token', 'sampleImage'])
                image = kwargs['cwd'] / 'assets/image-01.png'
                image.write_bytes(b'fixture')
                data = {'saved_path': str(image), 'content_type': 'image/png'}
            return subprocess.CompletedProcess(command, 0, json.dumps({'ok': True, 'data': data}).encode(), b'')

        with patch('workflow_plugins.workbench_feishu.subprocess.run', side_effect=lark_response), \
                patch.object(Workbench, '_start'):
            job = self.workbench.create(input_source)['job']
        directory = self.workbench._directory(job)
        self.assertEqual(job['source'], '飞书文档')
        self.assertIn(f'> 飞书文档来源：{url}', (directory / 'requirement.md').read_text(encoding='utf-8'))
        self.assertIn('![原型](assets/image-01.png)', (directory / 'requirement.md').read_text(encoding='utf-8'))
        self.assertTrue((directory / 'assets/image-01.png').is_file())
        self.assertIn('相对图片路径', self.workbench._prompt(job, 'propose', '', False, False))

    def test_feishu_import_failure_does_not_create_active_requirement(self):
        body = {'feature': 'review-example', 'feishu_url': 'https://example.feishu.cn/wiki/demo',
                'repositories': ['backend']}
        with patch('workflow_plugins.workbench.import_document', side_effect=PluginError('图片下载失败')):
            with self.assertRaisesRegex(PluginError, '图片下载失败'):
                self.workbench.create(body)
        self.assertIsNone(self.workbench.view()['job'])
        self.assertEqual(list(self.workbench.home.iterdir()), [])

    def test_intake_revision_review_archive_and_history(self):
        stage_status = {'propose': 'review_propose', 'apply': 'review_apply', 'archive': 'archived'}
        input_source = {'feature': 'review-example', 'filename': '需求.md', 'description': '# 需求',
                        'repositories': ['backend', 'frontend']}
        with patch.object(Workbench, '_status', side_effect=lambda _, command: stage_status[command]):
            self.workbench.create(input_source)
            job = self.wait_for('review_propose')
            self.assertEqual(job['source'], '需求.md')
            root = self.workbench._checkout(job)
            self.assertEqual(git(root / 'repos' / 'backend', 'branch', '--show-current'), 'helix/review-example')
            self.assertEqual(git(root / 'repos' / 'frontend', 'branch', '--show-current'), 'helix/review-example')
            original = self.root / 'repos/frontend'
            copied = root / 'repos/frontend'
            self.assertEqual(git(copied, 'remote'), '')
            self.assertEqual(resolve_target_branch(copied), resolve_target_branch(original))
            self.assertEqual(resolve_target_branch(copied)[0], 'main')
            self.assertEqual(git(self.root, 'status', '--porcelain'), '')
            document = job['documents'][0]
            self.assertEqual(self.workbench.document({'id': job['id'], **document})['markdown'], '# Initial')
            with self.assertRaises(PluginError):
                self.workbench.document({'id': job['id'], **document, 'name': '../../../../../.git/config'})
            first_version = job['review_digest']
            self.action(job, 'revise', feedback='Update the requirements.')
            job = self.wait_for('review_propose')
            self.assertNotEqual(job['review_digest'], first_version)
            with self.assertRaises(PluginError):
                self.action(job, 'apply', review_digest=first_version)
            self.action(job, 'apply')
            job = self.wait_for('review_apply')
            self.assertIn('verify-report.md', {doc['name'] for doc in job['documents']})
            self.action(job, 'archive')
            job = self.wait_for('archived')
            token = editor_home.set(self.home)
            try:
                self.assertIn(root, execution_roots(self.root)[0])
            finally:
                editor_home.reset(token)
            self.action(job, 'new')
            self.assertIsNone(self.workbench.view()['job'])
            self.assertTrue((root / 'docs/specs/completed/review-example/spec.md').exists())
