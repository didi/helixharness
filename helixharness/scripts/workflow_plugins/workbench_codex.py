"""Run one Helix command through the local Codex App Server."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from threading import Lock

from .contract import PluginError, require

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


class CodexTurn:
    def __init__(self):
        self.process = None
        self.pending = None
        self.lock = Lock()

    def _send(self, data):
        self.process.stdin.write(json.dumps(data, ensure_ascii=False) + '\n')
        self.process.stdin.flush()

    def answer(self, request_id, answers):
        with self.lock:
            require(self.pending is not None and request_id == self.pending['id'], '该提问已失效，请刷新。')
            questions = self.pending['questions']
            require(isinstance(answers, dict) and set(answers) == {q['id'] for q in questions},
                    '请回答当前所有问题。')
            payload = {}
            for question in questions:
                answer = answers[question['id']]
                require(isinstance(answer, str) and 0 < len(answer.strip()) <= 8000, '回答不能为空或超过 8000 字。')
                payload[question['id']] = {'answers': [answer.strip()]}
            self._send({'id': request_id, 'result': {'answers': payload}})
            self.pending = None

    def run(self, root, command, prompt, thread_id, notify):
        executable = shutil.which('codex')
        require(executable is not None, '未找到 Codex CLI，请安装并登录 Codex。')
        args = [executable, '--enable', 'multi_agent_v2', '--enable', 'default_mode_request_user_input',
                'app-server', '--listen', 'stdio://']
        skill = PLUGIN_ROOT / 'hosts' / 'codex' / 'skills' / command / 'SKILL.md'
        output = ''
        with subprocess.Popen(args, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, encoding='utf-8') as process:
            self.process = process
            try:
                self._send({'id': 1, 'method': 'initialize', 'params': {
                    'clientInfo': {'name': 'helix_workbench', 'title': 'HelixHarness Workbench', 'version': '1.0.0'},
                }})
                for line in process.stdout:
                    event = json.loads(line)
                    if 'method' in event and 'id' in event:
                        method = event['method']
                        if method != 'item/tool/requestUserInput':
                            self._send({'id': event['id'], 'error': {'code': -32601, 'message': 'Unsupported request'}})
                            continue
                        question = {'id': event['id'], 'questions': event['params']['questions']}
                        with self.lock:
                            self.pending = question
                        notify(question=question)
                    elif event.get('method') == 'serverRequest/resolved':
                        with self.lock:
                            if self.pending and self.pending['id'] == event['params'].get('requestId'):
                                self.pending = None
                        if self.pending is None:
                            notify(question=None)
                    elif event.get('method') == 'item/completed':
                        item = event['params'].get('item', {})
                        if item.get('type') == 'agentMessage' and event['params'].get('threadId') == thread_id:
                            output = (output + '\n\n' + item.get('text', '')).strip()[-12000:]
                            notify(message=output)
                    elif event.get('method') == 'turn/completed' and event['params'].get('threadId') == thread_id:
                        turn = event['params']['turn']
                        if turn['status'] != 'completed':
                            raise PluginError((turn.get('error') or {}).get('message') or 'Codex 执行已中断。')
                        return output
                    elif 'error' in event and 'method' not in event:
                        raise PluginError(event['error'].get('message', 'Codex App Server 请求失败。'))
                    elif event.get('id') == 1:
                        self._send({'method': 'initialized'})
                        params = {'cwd': str(root), 'approvalPolicy': 'never', 'sandbox': 'workspace-write'}
                        start = 'thread/start'
                        if thread_id:
                            start = 'thread/resume'
                            params.update(threadId=thread_id, excludeTurns=True)
                        self._send({'id': 2, 'method': start, 'params': params})
                    elif event.get('id') == 2:
                        thread_id = event['result']['thread']['id']
                        notify(thread_id=thread_id)
                        inputs = [{'type': 'text', 'text': prompt}]
                        if command:
                            inputs.append({'type': 'skill', 'name': command, 'path': str(skill)})
                        self._send({'id': 3, 'method': 'turn/start', 'params': {
                            'threadId': thread_id, 'input': inputs,
                        }})
                raise PluginError('Codex App Server 在阶段结束前退出。')
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                self.process = None
