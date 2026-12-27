"""User-selected idle shutdown."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from .contract import require

LEASE_SECONDS = 90
WARNING_SECONDS = 60
DEFAULT_SETTINGS = {'idle_minutes': 0}


class EditorControls:
    def __init__(self, server, directory, *, clock=time.monotonic):
        self.server, self.directory, self.clock = server, Path(directory), clock
        self.lock = threading.RLock()
        self.settings = dict(DEFAULT_SETTINGS)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.directory / 'preferences.json'
        if path.exists():
            try:
                value = json.loads(path.read_text(encoding='utf-8'))
                self.validate_settings(value)
                self.settings.update(value)
            except (ValueError, OSError):
                pass
        self.last_activity = clock()
        self.clients = {}
        self.stopping = False
        self.closed = threading.Event()

    @staticmethod
    def validate_settings(value):
        require(set(value) <= set(DEFAULT_SETTINGS), '未知服务设置。')
        require(type(value.get('idle_minutes', 0)) is int and value.get('idle_minutes', 0) in (0, 5, 30, 60),
                '请选择持续运行、5 分钟、30 分钟或 60 分钟。')

    def configure(self, value):
        from .storage import write_json
        with self.lock:
            self.validate_settings(value)
            self.settings.update(value)
            write_json(self.directory / 'preferences.json', self.settings)
            self.last_activity = self.clock()
            return self.status()

    def heartbeat(self, view, body):
        with self.lock:
            require(all(type(body.get(k, False)) is bool for k in ('active', 'dirty', 'busy')), '页面状态无效。')
            self.clients[view] = {'seen': self.clock(), 'dirty': body.get('dirty', False), 'busy': body.get('busy', False)}
            if body.get('active'):
                self.last_activity = self.clock()
            return self.status()

    def blockers(self):
        now = self.clock()
        self.clients = {k: v for k, v in self.clients.items() if now - v['seen'] <= LEASE_SECONDS}
        working = getattr(self.server, 'workbench_running', lambda: False)
        return working() or any(v['dirty'] or v['busy'] for v in self.clients.values())

    def status(self):
        with self.lock:
            pending = self.blockers()
            minutes = self.settings['idle_minutes']
            remaining = max(0, int(minutes * 60 - (self.clock() - self.last_activity))) if minutes else None
            return {'settings': dict(self.settings), 'remaining_seconds': remaining,
                    'protected': pending, 'stopping': self.stopping}

    def tick(self):
        with self.lock:
            status = self.status()
            if status['remaining_seconds'] == 0 and not status['protected']:
                self.stop()

    def start_monitor(self):
        def monitor():
            while not self.closed.wait(1):
                self.tick()
        threading.Thread(target=monitor, daemon=True).start()

    def stop(self):
        with self.lock:
            require(not self.blockers(), '其他页面有未保存修改或正在处理任务，请先保存或撤销后再关闭。')
            if not self.stopping:
                self.stopping = True
                threading.Thread(target=self.server.shutdown, daemon=True).start()
