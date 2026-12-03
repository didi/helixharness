"""Loopback-only personal workflow editor; never serves arbitrary filesystem paths."""
from __future__ import annotations

import json
import re
import secrets
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock, Thread

from .contract import PluginError, identifier, require
from .personal import empty_overlay, preview, read_overlay
from .skill_metadata import described_registrations as registrations
from .storage import (
    base_cache,
    private_root,
    read_binding,
    registration,
    request,
)


def state(repo):
    from .storage import repository_path_cache
    with repository_path_cache():
        return _state(repo)


def _state(repo):
    from .result_protocol import output_schema
    from .scopes import global_root, inherits, metadata
    result = {'recent_projects': recent_projects(), 'result_output_schema': output_schema(), 'repo_root': str(Path(repo).resolve()), 'binding': read_binding(repo),
              'registrations': registrations(repo), **metadata(repo)}
    try:
        result['overlay'] = read_overlay(repo)
    except (PluginError, OSError) as exc:
        result['overlay'] = empty_overlay()
        result['error'] = str(exc)
    from .recommendations import official_templates
    result['official_templates'] = official_templates()
    from .installations import install
    bundled = {p['id']: p for template in result['official_templates'] for p in template['plugins']}
    result['bundled_plugin_installations'] = [install(p) for p in bundled.values()]
    from .catalog import local_state
    result['platform_catalog'] = local_state()
    from .profiles import directory
    from .profiles import view as profile_view
    try:
        result['workflow_library'] = profile_view(repo)
        result['workflow_directory'] = directory(repo)
    except (PluginError, OSError) as exc:
        result['error'] = str(exc)
    from .editor_drafts import configuration_version
    # Preserve the existing corruption error path when the pointer is malformed.
    try:
        result['state_revision'] = configuration_version(repo)
        from .execution_policy import policy_view
        result['execution_policy'] = policy_view(repo)
    except (PluginError, OSError):
        result['state_revision'] = None
    cache_root = private_root(global_root() if inherits(repo) else repo)
    result['needs_sync'] = bool(result['binding']) and not (cache_root / 'adopted.json').exists()
    if result.get('error') or result['needs_sync'] or (not result['binding'] and not (cache_root / 'adopted.json').exists()):
        return result
    try:
        result['base_bundle'] = base_cache(repo)['bundle']
        result.update(preview(repo))
    except (PluginError, OSError) as exc:
        result['error'] = str(exc)
    return result


def catalog(endpoint, team_id=None):
    parsed = urllib.parse.urlparse(endpoint)
    require(parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in {'localhost', '127.0.0.1', '::1'}), 'platform requires HTTPS (loopback HTTP allowed)')
    require(parsed.netloc and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and parsed.path in {'', '/'}, 'platform must be an origin')
    return request({'endpoint': endpoint.rstrip('/')}, 'teams/' + identifier(team_id) + '/workflows' if team_id else 'teams')


def select_workflow(repo, body):
    """Build a selection preview without adopting it."""
    from .editor_drafts import EditorDrafts, configuration_version, workflow_candidate
    return EditorDrafts(repo).select(workflow_candidate(repo, body), body.get('overlay', read_overlay(repo)),
                                    body.get('state_revision', configuration_version(repo)))


def recent_projects(add=None):
    """Remember explicitly opened project paths without scanning the filesystem."""
    from .scopes import global_root
    path = global_root() / 'editor-projects.json'
    try:
        values = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(values, list):
            values = []
    except (OSError, ValueError):
        values = []
    values = [v for v in values if isinstance(v, str) and Path(v).is_absolute()]
    if add is not None:
        value = str(Path(add).resolve())
        values = [value] + [v for v in values if v != value]
        values = values[:30]
        from .storage import write_json
        write_json(path, values)
    return values


def make_server(repo=None, port=0):
    from .scopes import global_root
    initial_repo = Path(repo).resolve() if repo is not None else None
    repo = initial_repo or global_root()
    assets = Path(__file__).resolve().parents[2] / 'reference/workflow-editor'
    token = secrets.token_urlsafe(32)
    from .editor_drafts import EditorDrafts, workflow_candidate
    drafts = EditorDrafts(repo)
    request_lock = RLock()

    views = {}

    def serialized(method):
        def handle(handler):
            nonlocal repo, drafts
            from .scopes import editor_home
            home = handler.headers.get('X-HelixHarness-Home')
            view = handler.headers.get('X-HelixHarness-View', 'default')
            context = None
            try:
                require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', view), 'invalid editor view')
                if home:
                    require(Path(home).is_absolute(), 'configuration home must be absolute')
                    context = editor_home.set(Path(home).resolve())
                # Remote reads use thread-local configuration without blocking local interactions.
                if handler.path in {'/api/platform-catalog', '/api/platform-presentation'}:
                    return method(handler)
                with request_lock:
                    key = (str(global_root()), view)
                    if key not in views:
                        target = initial_repo or global_root()
                        views[key] = (target, EditorDrafts(target))
                    repo, drafts = views[key]
                    try:
                        return method(handler)
                    finally:
                        views[key] = (repo, drafts)
            except (PluginError, ValueError) as exc:
                handler.send(400, {'error': str(exc)})
            finally:
                if context is not None:
                    editor_home.reset(context)
        return handle

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # Do not log capability tokens or personal paths.

        def send(self, code, data, mime='application/json'):
            body = json.dumps(data, ensure_ascii=False).encode() if mime == 'application/json' else data
            self.send_response(code)
            self.send_header('Content-Type', mime + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def authorized(self, mutate=False):
            origin = f'http://127.0.0.1:{self.server.server_port}'
            require(self.headers.get('Host') == origin.removeprefix('http://'), 'invalid local Host')
            require(self.headers.get('Origin') in ({origin} if mutate else {None, origin}), 'foreign Origin rejected')
            require(secrets.compare_digest(self.headers.get('X-HelixHarness-Token', ''), token), 'local session token required')

        def execution_target(self, body):
            target = body.get('repo_root')
            if target == str(repo):
                return repo
            from .execution_projects import execution_roots
            require(body.get('all_projects') is True, '项目已切换，请刷新记录后重试。')
            known = {str(root) for root in execution_roots(repo)[0]}
            require(target in known, '只能查看或管理已登记项目的执行记录。')
            return Path(target)

        @serialized
        def do_GET(self):
            try:
                require(self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}', 'invalid local Host')
                if self.path == '/favicon.ico':
                    self.send_response(204)
                    self.end_headers()
                    return
                if self.path in {'/', '/app.js', '/executions.js', '/editor-tools.js', '/style.css'}:
                    name, mime = {'/': ('index.html', 'text/html'), '/app.js': ('app.js', 'text/javascript'), '/executions.js': ('executions.js', 'text/javascript'), '/editor-tools.js': ('editor-tools.js', 'text/javascript'), '/style.css': ('style.css', 'text/css')}[self.path]
                    self.send(200, (assets / name).read_bytes(), mime)
                    return
                self.authorized()
                if self.path == '/api/service':
                    self.send(200, getattr(self.server, 'service_info', {}))
                    return
                if self.path == '/api/editor-status':
                    require(hasattr(self.server, 'editor_controls'), '请通过 /helix:config --workflow 启动后台服务。')
                    controls = self.server.editor_controls
                    self.send(200, controls.status())
                    return
                if self.path == '/api/executions':
                    from .execution_view import execution_view
                    self.send(200, execution_view(repo))
                    return
                if self.path == '/api/executions-all':
                    from .execution_view import execution_directory
                    self.send(200, execution_directory(repo))
                    return
                require(self.path == '/api/state', 'unknown local route')
                self.send(200, state(repo))
            except (PluginError, OSError, ValueError) as exc:
                self.send(403, {'error': str(exc)})

        @serialized
        def do_POST(self):
            nonlocal repo, drafts
            try:
                self.authorized(mutate=True)
                require(self.headers.get('Content-Type', '').split(';')[0] == 'application/json', 'JSON body required')
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size <= 1024 * 1024, 'invalid request size')
                body = json.loads(self.rfile.read(size))
                require(isinstance(body, dict), 'JSON object required')
                if self.path == '/api/service-stop':
                    require(hasattr(self.server, 'service_info'), 'not a managed service')
                    self.send(200, {'stopping': True})
                    Thread(target=self.server.shutdown, daemon=True).start()
                    return
                if self.path.startswith('/api/editor-'):
                    require(hasattr(self.server, 'editor_controls'), '请通过 /helix:config --workflow 启动后台服务。')
                    controls = self.server.editor_controls
                    route = self.path.removeprefix('/api/editor-')
                    if route == 'heartbeat':
                        key = (str(global_root()), self.headers.get('X-HelixHarness-View', 'default'))
                        result = controls.heartbeat(key, body)
                    elif route == 'settings':
                        result = controls.configure(body.get('settings', {}))
                    elif route == 'stop':
                        controls.stop()
                        result = {'stopping': True}
                    else:
                        raise PluginError('未知服务操作。')
                    self.send(200, result)
                    return
                if self.path == '/api/workflow-check':
                    from .editor_validation import check_workflow
                    value = body.get('repo_root')
                    require(isinstance(value, str) and Path(value).is_absolute() and Path(value).is_dir(),
                            '工作流目录不存在，请刷新列表。')
                    result = check_workflow(Path(value).resolve(), body.get('profile_id'))
                elif self.path == '/api/next-steps':
                    from .guidance import safe_next_steps
                    from .scopes import is_global
                    target = self.execution_target(body)
                    require(not is_global(target), '请先选择实际项目。')
                    result = safe_next_steps(target, body.get('feature'), body.get('host', 'codex'))
                elif self.path == '/api/execution-record':
                    from .execution_view import set_execution_deleted
                    result = set_execution_deleted(self.execution_target(body), body.get('feature'), body.get('deleted'))
                elif self.path == '/api/platform-catalog':
                    from .catalog import discover
                    result = discover(body.get('endpoint', ''))
                elif self.path == '/api/platform-settings':
                    from .catalog import configure as configure_catalog
                    result = configure_catalog(body.get('endpoint', ''))
                elif self.path == '/api/catalog-download':
                    from .catalog import download, installed
                    result = download(body['endpoint'], body['kind'], body['id'], body['version'], body['digest'])
                    result['installed'] = installed()
                elif self.path == '/api/platform-presentation':
                    from .catalog import presentation
                    result = presentation(body['endpoint'])
                elif self.path == '/api/catalog-use':
                    from .catalog import ensure_available, installed, use_workflow
                    result = ensure_available(body['endpoint'], body['kind'], body['id'], body['version'], body['digest'])
                    if body['kind'] == 'workflows':
                        use_workflow(repo, body['digest'], body.get('state_revision'))
                        result = {**state(repo), 'installation_result': result}
                    else:
                        result['installed'] = installed()
                elif self.path == '/api/catalog-workflow':
                    from .catalog import (
                        workflow_candidate as catalog_workflow_candidate,
                    )
                    base, overlay = catalog_workflow_candidate(repo, body['digest'])
                    result = drafts.select(base, overlay, body.get('state_revision'))
                elif self.path in {'/api/execution-policy-view', '/api/execution-policy'}:
                    from .execution_policy import policy_view, set_policy
                    from .profiles import creation_target
                    target = creation_target(repo, body.get('target'))
                    if self.path == '/api/execution-policy':
                        set_policy(target, body.get('mode'), body.get('profile_id'), body.get('state_revision'))
                        result = state(repo)
                        result['execution_policy'] = policy_view(target)
                    else:
                        result = policy_view(target)
                elif self.path == '/api/scope':
                    require(body.get('scope') in {'global', 'project'}, 'invalid scope')
                    target = global_root()
                    if body['scope'] == 'project':
                        require(isinstance(body.get('repo_root'), str) and body['repo_root'].strip(), '请填写项目目录。')
                        target = Path(body['repo_root']).expanduser()
                        require(target.is_absolute() and target.is_dir(), '项目目录必须是存在的绝对路径。')
                        target = target.resolve()
                        recent_projects(target)
                    result = state(target)
                    repo, drafts = target, EditorDrafts(target)
                elif self.path == '/api/inherit':
                    from .scopes import is_global
                    require(not is_global(repo), '全局配置不能继承自己。')
                    require(read_binding(global_root()) is not None, '请先保存个人全局配置。')
                    result = drafts.select(base_cache(global_root()), read_overlay(global_root()),
                                           body.get('state_revision'), inherit_global=True)
                elif self.path == '/api/recommendations':
                    from .recommendations import directory
                    result = directory(body.get('endpoint'))
                elif self.path == '/api/template':
                    from .recommendations import template_candidate
                    base, overlay = template_candidate(repo, body['template_id'], body.get('parameters'),
                                                       replace_personal=body.get('replace_personal', False))
                    result = drafts.select(base, overlay, body.get('state_revision'))
                elif self.path == '/api/profile-apply-template':
                    from .profiles import apply_template
                    apply_template(repo, body['template_id'], body.get('parameters'), body.get('state_revision'))
                    result = state(repo)
                elif self.path == '/api/profile-directory':
                    from .profiles import (
                        creation_target,
                        directory_record,
                        read_library,
                    )
                    from .storage import local_binding, write_json
                    target = creation_target(repo, {'scope': 'project', 'repo_root': body.get('repo_root')})
                    require(read_library(target)['profiles'] or local_binding(target) is not None,
                            '此目录没有单独保存的工作流，请通过「新增工作流」创建并指定目录。')
                    write_json(*directory_record(target))
                    result = state(target)
                    repo, drafts = target, EditorDrafts(target)
                elif self.path == '/api/profile-new':
                    from .editor_drafts import configuration_version
                    from .profiles import candidate, creation_target, new_metadata
                    from .recommendations import template_candidate
                    require(body.get('state_revision') == configuration_version(repo),
                            '配置已在其他页面改变，请刷新后重新选择。')
                    target = creation_target(repo, body.get('target'))
                    profile = new_metadata(body.get('name'), body.get('description', ''))
                    if body.get('source') == 'template':
                        base, overlay = template_candidate(repo, body['source_id'], body.get('parameters'), replace_personal=True)
                    elif body.get('source') == 'catalog':
                        from .catalog import ensure_available
                        from .catalog import workflow_candidate as catalog_candidate
                        entry = body['catalog_entry']
                        require(entry['digest'] == body['source_id'], '目录选择已变化，请重新选择。')
                        ensure_available(entry['endpoint'], 'workflows', entry['id'], entry['version'], entry['digest'])
                        base, overlay = catalog_candidate(repo, entry['digest'])
                    else:
                        require(body.get('source') == 'profile', '请选择已有方案或官方模板。')
                        base, overlay, _ = candidate(repo, body['source_id'])
                    target_drafts = EditorDrafts(target)
                    result = target_drafts.select(base, overlay, configuration_version(target), profile=profile,
                                                  independent=(body.get('target') or {}).get('scope') == 'project')
                    repo, drafts = target, target_drafts
                elif self.path == '/api/profile-delete':
                    from .profiles import delete_profile
                    delete_profile(repo, body['profile_id'], body.get('state_revision'), body.get('replacement_id'))
                    result = state(repo)
                elif self.path == '/api/profile-view':
                    from .profiles import configuration_preview
                    value = body.get('repo_root')
                    require(isinstance(value, str) and value.strip(), '请选择工作流所在目录。')
                    target = Path(value).expanduser()
                    require(target.is_absolute() and target.is_dir(), '工作流目录不存在，请刷新列表。')
                    result = configuration_preview(target.resolve(), body['profile_id'])
                elif self.path == '/api/profile-open':
                    from .profiles import candidate
                    base, overlay, profile = candidate(repo, body['profile_id'])
                    result = drafts.select(base, overlay, body.get('state_revision'), profile=profile)
                elif self.path == '/api/catalog':
                    result = catalog(body['endpoint'], body.get('team_id'))
                elif self.path == '/api/bind':
                    result = drafts.select(workflow_candidate(repo, body), body.get('overlay', read_overlay(repo)), body.get('state_revision'))
                elif self.path == '/api/sync':
                    from .recommendations import official_base
                    from .storage import snapshot_base, workflow_route
                    binding = read_binding(repo)
                    require(binding is not None, '请先选择工作流。')
                    if binding.get('kind') == 'catalog':
                        from .catalog import workflow_base
                        bundle = workflow_base(binding)
                    else:
                        bundle = official_base(binding) if binding.get('kind') == 'official' else request(binding, workflow_route(binding) + '/bundle')
                    result = drafts.select(snapshot_base(repo, binding, bundle), read_overlay(repo), body.get('state_revision'))
                elif self.path == '/api/select-input-path':
                    from .directory_picker import select_input_path
                    result = {'path': select_input_path(repo, body.get('kind'))}
                elif self.path == '/api/select-directory':
                    from .directory_picker import select_directory
                    result = {'path': select_directory()}
                elif self.path == '/api/register':
                    if 'state_revision' in body:
                        from .editor_drafts import configuration_version
                        require(body['state_revision'] == configuration_version(repo),
                                '配置作用范围或内容已改变，请刷新后再关联 Skill。')
                    result = registration(repo, body['id'], body['path'], body.get('entry', 'SKILL.md'), body.get('files'),
                                          allowed_positions=body.get('allowed_positions'))
                elif self.path == '/api/preview':
                    result = drafts.preview(body)
                elif self.path == '/api/save':
                    result = drafts.save(body)
                elif self.path == '/api/reset':
                    result = drafts.preview({**body, 'overlay': empty_overlay()})
                else:
                    raise PluginError('unknown local route')
                self.send(200, result)
            except (PluginError, OSError, ValueError, KeyError, TypeError) as exc:
                self.send(400, {'error': str(exc)})

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.session_token = token
    server.local_url = f'http://127.0.0.1:{server.server_port}/#token={token}'
    return server


def configure(repo=None, port=0, no_browser=False):
    from .editor_service import open_editor
    return open_editor(repo, port, no_browser)
