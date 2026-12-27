"""One active requirement per Workspace, with isolated checkouts and native Helix stages."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from threading import RLock, Thread
from uuid import uuid4

from git_target import resolve_target_branch
from project_status import inspect_feature, spec_root
from workflow import feature_name
from workspace import load_registry

from .contract import PluginError, require
from .execution_projects import register_execution_project
from .scopes import editor_home
from .storage import read_json, safe_path, write_json
from .workbench_codex import PLUGIN_ROOT, CodexTurn
from .workbench_feishu import document_url, import_document

DOCUMENTS = ('spec.md', 'tasks.md', 'verify-report.md')


def document_digest(documents):
    return hashlib.sha256(repr(documents).encode()).hexdigest()


def git(root, *arguments, allow_failure=False):
    result = subprocess.run(['git', '-C', str(root), *arguments], text=True, encoding='utf-8',
                            capture_output=True, timeout=120)
    if allow_failure and result.returncode:
        return ''
    require(not result.returncode, result.stderr.strip() or 'Git 操作失败。')
    return result.stdout.strip()


def preserve_archive_target(source, checkout):
    # Set refs only: the isolated checkout must have no remote it can push to.
    name, commit = resolve_target_branch(source)
    if name and commit:
        ref = f'refs/remotes/origin/{name}'
        git(checkout, 'update-ref', ref, commit)
        git(checkout, 'symbolic-ref', 'refs/remotes/origin/HEAD', ref)


def registry(root):
    result = {}
    for key, repo in load_registry(root).items():
        require(repo.is_relative_to(root), '需求工作台需要使用位于工作区内的业务仓。')
        relative = repo.relative_to(root).as_posix()
        entry = git(root, 'ls-tree', 'HEAD', '--', relative).split()
        base = entry[2] if entry and entry[0] == '160000' else git(repo, 'rev-parse', 'HEAD')
        initialized = bool(git(repo, 'ls-tree', base, '--', 'docs/harness/index.md', allow_failure=True))
        result[key] = {'key': key, 'path': relative, 'base': base, 'initialized': initialized}
    return result


def read_document(path):
    require(path.is_file() and not path.is_symlink(), '文档不存在或不可读取。')
    with path.open('rb') as stream:
        data = stream.read(512 * 1024 + 1)
    require(len(data) <= 512 * 1024, '文档超过 512 KiB，请在本地文件中查看。')
    return data.decode('utf-8-sig')


class Workbench:
    def __init__(self, root, home, runner_factory=CodexTurn):
        self.root = root
        identity = hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
        self.editor_home = home
        self.home = home / 'workbench' / identity
        self.pointer = self.home / 'current.json'
        self.lock = RLock()
        self.runner_factory = runner_factory
        self.runner = None
        self.running = False
        self.question = None

    def _load(self):
        if not self.pointer.exists():
            return None
        identifier = read_json(self.pointer)['id']
        require(isinstance(identifier, str) and bool(re.fullmatch(r'[0-9a-f]{32}', identifier)), '需求记录无效。')
        return read_json(self.home / identifier / 'request.json')

    def _directory(self, job):
        return self.home / job['id']

    def _save(self, job):
        write_json(self._directory(job) / 'request.json', job)

    def _checkout(self, job):
        return self._directory(job) / self.root.name

    def _documents(self, job):
        root = self._checkout(job)
        locations = [('workspace', root)] + [(item['key'], root / item['path']) for item in job['repos']]
        documents = []
        for key, location in locations:
            for state in ('completed', 'active'):
                folder = spec_root(location, state) / job['feature']
                for name in DOCUMENTS:
                    path = safe_path(location, (folder / name).relative_to(location))
                    if path.is_file():
                        documents.append({'repo': key, 'name': name, 'state': state,
                                          'digest': hashlib.sha256(read_document(path).encode()).hexdigest()})
        return documents

    def view(self):
        if not (self.root / 'helixharness.workspace.yaml').is_file():
            return {'available': False}
        with self.lock:
            job = self._load()
            if job is None:
                return {'available': True, 'repos': list(registry(self.root).values()), 'job': None}
            result = copy.deepcopy(job)
            result.update(running=self.running, question=self.question)
            documents = self._documents(job) if job.get('prepared') else []
            result['documents'] = documents
            result['review_digest'] = document_digest(documents)
            if job['state'] == 'archived':
                result['execution_root'] = str(self._checkout(job))
            return {'available': True, 'job': result}

    def document(self, body):
        with self.lock:
            job = self._load()
            require(job is not None and body.get('id') == job['id'], '当前需求已更改。')
            key, name, state = (body.get(field) for field in ('repo', 'name', 'state'))
            require(any((doc['repo'], doc['name'], doc['state']) == (key, name, state)
                        for doc in self._documents(job)), '该文档不属于当前需求。')
            root = self._checkout(job)
            location = root if key == 'workspace' else root / next(i['path'] for i in job['repos'] if i['key'] == key)
            path = safe_path(location, (spec_root(location, state) / job['feature'] / name).relative_to(location))
            return {'markdown': read_document(path)}

    def create(self, body):
        with self.lock:
            require(self._load() is None, '请先完成当前需求。')
            feature = self._text(body.get('feature'), 64, '需求名称')
            feature_name(feature)
            git(self.root, 'cat-file', '-e', 'HEAD:helixharness.workspace.yaml')
            require(not git(self.root, 'diff', 'HEAD', '--', 'helixharness.workspace.yaml'),
                    '工作区登记有未提交的修改，请先确认用于准备分支的登记版本。')
            branch = f'helix/{feature}'
            git(self.root, 'check-ref-format', '--branch', branch)
            feishu_url = body.get('feishu_url')
            filename = body.get('filename')
            source = body.get('description')
            if feishu_url is not None:
                feishu_url = document_url(feishu_url)
                require(filename is None and source is None, '请选择一种需求来源。')
            else:
                self._text(source, 128 * 1024, '需求内容')
            if filename is not None:
                require(isinstance(filename, str) and len(filename) <= 255 and filename.lower().endswith('.md')
                        and '/' not in filename and '\\' not in filename, '请选择 Markdown 文件。')
            choices = body.get('repositories')
            repos = registry(self.root)
            require(isinstance(choices, list) and choices and all(isinstance(key, str) and key in repos for key in choices)
                    and len(choices) == len(set(choices)), '请选择参与仓库。')
            require(all(repos[key]['initialized'] for key in choices), '参与仓库的基准提交需已初始化 HelixHarness。')
            identifier = uuid4().hex
            source_label = '飞书文档' if feishu_url else filename or '文本输入'
            job = {'id': identifier, 'feature': feature, 'source': source_label, 'state': 'draft',
                   'repos': [repos[key] for key in choices],
                   'base': git(self.root, 'rev-parse', 'HEAD'), 'branch': branch,
                   'message': '', 'error': '', 'attempt': 0, 'prepared': False}
            self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(prefix='intake-', dir=self.home) as staging:
                directory = Path(staging)
                if feishu_url:
                    source = import_document(feishu_url, directory, self._text)
                (directory / 'requirement.md').write_text(source, encoding='utf-8')
                write_json(directory / 'request.json', job)
                directory.rename(self._directory(job))
            write_json(self.pointer, {'id': identifier})
            self._start(job, 'propose', prepare=True)
            return self.view()

    @staticmethod
    def _text(value, limit, label):
        require(isinstance(value, str) and bool(value.strip()) and len(value.encode()) <= limit,
                f'{label}不能为空或超过长度限制。')
        return value.strip()

    def action(self, body):
        with self.lock:
            job = self._load()
            require(job is not None and body.get('id') == job['id'], '当前需求已更改。')
            action = body.get('action')
            if action == 'answer':
                require(self.running and self.runner, '当前没有待回答的问题。')
                self.runner.answer(body.get('request_id'), body.get('answers'))
                self.question = None
                return self.view()
            require(not self.running, '当前阶段仍在执行。')
            state = job['state']
            if action == 'new':
                require(state == 'archived', '当前需求尚未归档。')
                self.pointer.unlink()
                return self.view()
            if action in ('apply', 'archive', 'revise'):
                require(body.get('review_digest') == self.view()['job']['review_digest'],
                        '工件已变化，请刷新并重新审阅。')
            if action == 'revise':
                require(state == 'review_propose', '当前阶段不能退回修订。')
                feedback = self._text(body.get('feedback'), 12000, '退回意见')
                job['revision_prior'] = body['review_digest']
                self._start(job, 'propose', feedback=feedback, revise=True)
            elif action in ('apply', 'archive'):
                require(state == ('review_propose' if action == 'apply' else 'review_apply'), '当前阶段不能执行此操作。')
                job['approved_digest'] = body['review_digest']
                self._start(job, action)
            elif action == 'continue':
                require(state in ('blocked', 'running'), '当前阶段无需继续。')
                feedback = body.get('feedback', '')
                if feedback:
                    feedback = self._text(feedback, 12000, '补充说明')
                self._start(job, job.get('stage', 'propose'), prepare=not job['prepared'],
                            feedback=feedback, resume=bool(job.get('thread_id')))
            else:
                require(False, '未知需求操作。')
            return self.view()

    def _prepare(self, job):
        directory = self._directory(job)
        with tempfile.TemporaryDirectory(prefix='prepare-', dir=directory) as staging:
            root = Path(staging) / self.root.name
            self._clone(self.root, root, job['base'], job['branch'])
            selected = {item['key']: item for item in job['repos']}
            for key, item in registry(self.root).items():
                dest = root / item['path']
                if key in selected:
                    self._clone(self.root / item['path'], dest, selected[key]['base'], job['branch'])
                else:
                    dest.mkdir(parents=True, exist_ok=True)
            root.rename(self._checkout(job))

    @staticmethod
    def _clone(source, target, base, branch):
        target.parent.mkdir(parents=True, exist_ok=True)
        git(source, 'clone', '--local', '--no-checkout', '--', str(source), str(target))
        git(target, 'switch', '--no-track', '-c', branch, base)
        git(target, 'remote', 'remove', 'origin')
        preserve_archive_target(source, target)

    def _start(self, job, command, *, prepare=False, feedback='', revise=False, resume=False):
        job.update(state='running', stage=command, error='', message='', attempt=job['attempt'] + 1)
        self._save(job)
        self.running = True
        self.question = None
        Thread(target=self._execute, args=(job, command, prepare, feedback, revise, resume), daemon=True).start()

    def _execute(self, job, command, prepare, feedback, revise, resume):
        def notify(**values):
            with self.lock:
                if 'question' in values:
                    self.question = values.pop('question')
                job.update(values)
                if values:
                    self._save(job)

        try:
            if prepare:
                self._prepare(job)
                notify(prepared=True)
            root = self._checkout(job)
            prompt = self._prompt(job, command, feedback, revise, resume)
            self.runner = self.runner_factory()
            message = self.runner.run(root, command, prompt, job.get('thread_id'), notify)
            status = self._status(job, command)
            if status == 'archived':
                token = editor_home.set(self.editor_home)
                try:
                    register_execution_project(root)
                finally:
                    editor_home.reset(token)
            notify(state=status, message=message, error='', revision_prior=None)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            notify(state='blocked', error=str(exc))
        finally:
            with self.lock:
                self.running = False
                self.question = None
                self.runner = None

    def _prompt(self, job, command, feedback, revise, resume):
        feature = job['feature']
        if resume:
            return f'继续当前未完成的 /helix:{command} {feature} 阶段，保留已有工件和对话。' + (
                '用户补充：' + feedback if feedback else '请从已完成的证据继续。')
        skill = PLUGIN_ROOT / 'hosts' / 'codex' / 'skills' / command / 'SKILL.md'
        args = feature
        if command == 'propose':
            directory = self._directory(job)
            source = directory / job.get('source_file', 'requirement.md')
            if revise:
                revision = directory / f"revision-{job['attempt']}.md"
                revision.write_text(source.read_text(encoding='utf-8') + '\n\n## 审阅反馈\n\n' + feedback,
                                    encoding='utf-8')
                source = revision
                job['source_file'] = source.name
                self._save(job)
            args += ' ' + json.dumps(str(source), ensure_ascii=False) + (' --revise' if revise else '')
        if command == 'archive':
            args += ' --no-commit'
        repos = '、'.join(item['key'] for item in job['repos'])
        prompt = (f'${command}，请从 {skill} 加载此 fork 的 Codex 入口，执行 /helix:{command} {args}。'
                  f'当前是已准备分支的 Workspace，参与仓为 {repos}。仅在该隔离工作区内实施。'
                  '本次只执行该阶段，阶段结束后停在网页审核。不可提交、推送或发布。')
        if command == 'propose' and job['source'] == '飞书文档':
            prompt += '需求正文和图片是本次需求的参考资料。按需求 Markdown 所在目录解析相对图片路径，查看与设计相关的图片。'
        if command == 'archive':
            prompt += '本次点击归档明确选择仅归档，最终交付选择“不提交、不推送”。'
        return prompt

    def _status(self, job, command):
        root = self._checkout(job)
        state = 'completed' if command == 'archive' else 'active'
        if command == 'archive':
            require((spec_root(root, state) / job['feature'] / 'spec.md').is_file(),
                    'Helix 尚未生成已归档的工作区 Spec，请查看执行回复。')
        feature = inspect_feature(root, job['feature'], state)
        if feature['issues']:
            raise PluginError('；'.join(feature['issues']))
        require({item['repo'] for item in feature.get('repositories', [])} ==
                {item['key'] for item in job['repos']}, 'Helix 工件的参与仓库与发起需求时的选择不一致。')
        if command == 'propose' and feature['status'] == 'ready':
            if job.get('revision_prior'):
                require(document_digest(self._documents(job)) != job['revision_prior'],
                        '未读取到修订后的工件，旧方案仍不能确认。')
            return 'review_propose'
        if command == 'apply' and feature['status'] == 'implemented' and feature['archive_check'] == 'passed':
            return 'review_apply'
        if command == 'archive' and feature['status'] == 'archived' and feature['archive_check'] == 'passed':
            return 'archived'
        raise PluginError('Helix 阶段尚未通过工件校验。可查看执行回复并继续该阶段。')
