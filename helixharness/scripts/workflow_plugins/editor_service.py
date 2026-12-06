"""One authenticated, reusable loopback editor per local user."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

DEFAULT_PORT = 7863
PROTOCOL = 1


def runtime_root():
    from workflow_plugins.scopes import user_directory
    return user_directory('HELIXHARNESS_EDITOR_RUNTIME_DIR', '.cache/helixharness/workflow-editor')


def source_identity():
    root = Path(__file__).resolve().parents[2]
    paths = sorted((root / 'scripts/workflow_plugins').glob('*.py'))
    paths += sorted((root / 'reference/workflow-editor').glob('*'))
    paths += [root / '.codex-plugin/plugin.json', root / '.claude-plugin/marketplace.json',
              root / 'reference/workflow-templates.json', root / 'reference/workflow-plugin-catalog.json',
              root / 'scripts/workflow_plugins_cli.py']
    checksum = hashlib.sha256()
    for path in paths:
        if path.is_file():
            checksum.update(str(path.relative_to(root)).encode())
            checksum.update(path.read_bytes())
    return {'plugin_root': str(root), 'source_digest': checksum.hexdigest()}


def request(record, route, body=None):
    origin = 'http://127.0.0.1:' + str(int(record['port']))
    headers = {'X-HelixHarness-Token': record['token'], 'Origin': origin,
               'Content-Type': 'application/json'}
    req = urllib.request.Request(origin + '/api/' + route, headers=headers,
                                 data=None if body is None else json.dumps(body).encode())
    with urllib.request.urlopen(req, timeout=1) as response:
        return json.load(response)


def read_live(path):
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
        info = request(record, 'service')
        if info.get('protocol') == PROTOCOL and info.get('pid') == record.get('pid'):
            return record, info
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None, None


def open_in_browser(url):
    """Use the Windows default browser from WSL unless BROWSER is set."""
    if (
        sys.platform == 'linux'
        and 'microsoft' in platform.release().lower()
        and not os.environ.get('BROWSER')
    ):
        launcher = shutil.which('rundll32.exe')
        if launcher:
            try:
                result = subprocess.run(
                    [launcher, 'url.dll,FileProtocolHandler', url],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                if result.returncode == 0:
                    return True
            except (OSError, subprocess.TimeoutExpired):
                pass
    return webbrowser.open(url)


def open_editor(repo=None, port=0, no_browser=False):
    """Reuse a healthy service; serialize simultaneous launches and stale recovery."""
    from workflow_plugins.file_lock import acquire
    from .scopes import global_root

    directory = runtime_root()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory.chmod(0o700)
    path = directory / 'service.json'
    with (directory / 'start.lock').open('a') as lock:
        acquire(lock)
        if not port:
            try:
                previous_port = json.loads(path.read_text(encoding='utf-8')).get('port')
                if type(previous_port) is int and 0 < previous_port < 65536:
                    port = previous_port
            except (OSError, ValueError, AttributeError):
                pass
        record, info = read_live(path)
        identity = source_identity()
        reused = bool(record)
        if record and any(info.get(key) != value for key, value in identity.items()):
            # Only stop the authenticated service whose recorded PID was verified.
            request(record, 'service-stop', {})
            for _ in range(50):
                if read_live(path)[0] is None:
                    break
                time.sleep(.1)
            else:
                raise ValueError('工作流服务仍在退出，请稍后重试。')
            port = record['port']
            record = None
            reused = False
        if record is None:
            path.unlink(missing_ok=True)
            chosen_port = port or DEFAULT_PORT
            environment = dict(os.environ)
            # A shared server must not inherit the first project's configuration.
            environment.pop('HELIXHARNESS_WORKFLOW_HOME', None)
            with (directory / 'service.log').open('ab') as log:
                process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--serve', str(chosen_port)],
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                           start_new_session=os.name != 'nt', env=environment,
                                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            for _ in range(100):
                record, _ = read_live(path)
                if record:
                    break
                if process.poll() is not None:
                    raise ValueError(f'工作流服务启动失败（端口 {chosen_port}）；请检查 {directory / "service.log"}。')
                time.sleep(.1)
            else:
                process.terminate()
                raise ValueError('工作流服务启动超时，请重试。')
        project = str(Path(repo).resolve()) if repo is not None else ''
        fragment = urllib.parse.urlencode({'token': record['token'], 'project': project,
                                          'home': str(global_root())})
        origin = 'http://127.0.0.1:' + str(record['port']) + '/'
        if not no_browser and not open_in_browser(origin + '#' + fragment):
            print('未能自动打开配置页。请检查系统默认浏览器或 BROWSER 设置，再运行 helix workflow。', file=sys.stderr)
        # Capability tokens are never printed or included in the command result.
        print(('已复用' if reused else '已启动') + '本地工作流服务：' + origin, flush=True)
        return {'url': origin, 'pid': record['pid'], 'reused': reused, 'repo_root': project}


def serve(port):
    from workflow_plugins.local_config import make_server

    os.umask(0o077)
    directory = runtime_root()
    server = make_server(port=port)
    from workflow_plugins.editor_controls import EditorControls
    server.editor_controls = EditorControls(server, directory)
    server.editor_controls.start_monitor()
    server.service_info = {'protocol': PROTOCOL, 'pid': os.getpid(), **source_identity()}
    record = {**server.service_info, 'port': server.server_port, 'token': server.session_token}
    path = directory / 'service.json'
    pending = directory / ('service-' + str(os.getpid()) + '.pending')
    pending.write_text(json.dumps(record))
    pending.replace(path)
    try:
        server.serve_forever(poll_interval=.1)
    finally:
        server.editor_controls.closed.set()
        server.server_close()
        try:
            if json.loads(path.read_text(encoding='utf-8')).get('pid') == os.getpid():
                path.unlink()
        except (OSError, ValueError):
            pass


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if len(sys.argv) != 3 or sys.argv[1] != '--serve':
        raise SystemExit('Internal editor service entry point')
    serve(int(sys.argv[2]))
