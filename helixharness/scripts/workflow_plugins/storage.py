"""Private checkout state and immutable source snapshots (no credentials)."""
from __future__ import annotations

from workflow_plugins.file_lock import acquire
import hashlib
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .contract import (
    PluginError,
    canonical,
    digest,
    identifier,
    relative,
    require,
    validate_bundle,
)


def filesystem_path(path):
    """Use the Win32 extended namespace for controller I/O, including UNC shares."""
    path = Path(path).absolute()
    if os.name != 'nt':
        return path
    name = str(path)
    if name.startswith(('\\\\?\\', '\\\\.\\')):
        return path
    if name.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + name[2:])
    return Path('\\\\?\\' + name)


def safe_path(root, relative_path):
    relative(relative_path.as_posix() if isinstance(relative_path, Path) else str(relative_path))
    root = Path(root).resolve()
    result = root / relative_path
    current = root
    for part in Path(relative_path).parts:
        current = current / part
        require(not current.is_symlink(), 'symlink resource rejected')
    require(result.resolve().is_relative_to(root), 'resource escaped root')
    return result


def read_json(path):
    path = filesystem_path(path)
    require(not path.is_symlink(), 'symlink state rejected')
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise PluginError(f'missing or invalid local state: {Path(path).name}') from exc


def write_json(path, value):
    path = filesystem_path(path)
    require(not path.is_symlink(), 'symlink state rejected')
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.tmp-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(canonical(value) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def private_root(repo, create=False):
    from .scopes import global_root, is_global
    if is_global(repo):
        path = safe_path(global_root(), 'runtime')
        if create:
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path
    path = safe_path(repo, '.helixharness/workflow-plugins')
    if create:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Local source paths and feature inputs must never become repository data.
        result = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--git-path', 'info/exclude'], capture_output=True, text=True)
        if result.returncode == 0:
            excluded = Path(result.stdout.strip())
            if not excluded.is_absolute():
                excluded = Path(repo) / excluded
            require(not excluded.is_symlink(), 'unsafe git exclude')
            excluded.parent.mkdir(parents=True, exist_ok=True)
            existing = excluded.read_text(encoding='utf-8') if excluded.exists() else ''
            rule = '/.helixharness/workflow-plugins/'
            if rule not in existing.splitlines():
                with excluded.open('a') as stream:
                    stream.write('\n' + rule + '\n')
    return path


_repository_paths = ContextVar('repository_paths', default=None)


@contextmanager
def repository_path_cache():
    """Resolve Git metadata once per read operation, never cache configuration contents."""
    token = _repository_paths.set({})
    try:
        yield
    finally:
        _repository_paths.reset(token)


def repository_binding_path(repo):
    cache = _repository_paths.get()
    if cache is None:
        return _repository_binding_path(repo)
    key = Path(repo).resolve()
    if key not in cache:
        cache[key] = _repository_binding_path(key)
    return cache[key]


def _repository_binding_path(repo):
    """Use Git's common directory so linked worktrees share connection settings only."""
    from .scopes import global_root, is_global
    if is_global(repo):
        return safe_path(global_root(), 'binding.json')
    result = subprocess.run(['git', '-C', str(repo), 'rev-parse', '--git-common-dir'],
                            capture_output=True, text=True)
    if result.returncode != 0:
        return private_root(repo) / 'binding.json'
    common = Path(result.stdout.strip())
    if not common.is_absolute():
        common = Path(repo) / common
    return safe_path(common, 'helixharness/workflow-plugins/binding.json')


def local_binding(repo):
    """Read only the current repository-common configuration location."""
    path = repository_binding_path(repo)
    old = private_root(repo) / 'binding.json'
    require(path == old or not old.exists(), '旧 worktree 插件配置不再支持，请在工作流页面重新配置。')
    return read_json(path) if path.exists() else None


def read_binding(repo):
    from .scopes import global_root, inherits
    return local_binding(global_root()) if inherits(repo) else local_binding(repo)


class PlatformUnavailable(PluginError):
    """Only temporary transport/server failures permit a verified cache fallback."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PluginError('platform redirect rejected')


def request(binding, suffix, *, method='GET', body=None, timeout=30):
    headers = {'Content-Type': 'application/json'}
    url = binding['endpoint'] + '/workflow-plugins/api/' + suffix
    req = urllib.request.Request(url, data=canonical(body).encode() if body is not None else None, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            data = response.read(16 * 1024 * 1024 + 1)
        require(len(data) <= 16 * 1024 * 1024, 'platform bundle too large')
        return json.loads(data)
    except urllib.error.HTTPError as exc:
        message = f'platform HTTP {exc.code}'
        try:
            payload = json.loads(exc.read(8192))
            detail = payload.get('detail') if isinstance(payload, dict) else None
            if isinstance(detail, str) and detail.strip():
                if exc.code == 409 and detail == 'Project has not explicitly adopted a revision':
                    detail = '所选团队流程尚未发布并启用。请先在平台点击“发布并启用”，再回到这里选择流程。'
                message += ': ' + detail[:2000]
        except (OSError, ValueError):
            pass
        if exc.code >= 500:
            raise PlatformUnavailable(message) from exc
        raise PluginError(message) from exc
    except OSError as exc:
        raise PlatformUnavailable('platform temporarily unavailable') from exc
    except ValueError as exc:
        raise PluginError('invalid platform response') from exc


def resolve_binding(repo, endpoint, project_id=None, *, team_id=None, workflow_id=None):
    require(bool(project_id) != bool(workflow_id), 'choose --project-id or --team-id with --workflow-id')
    require(not workflow_id or team_id, '--workflow-id requires --team-id')
    if workflow_id:
        identifier(team_id)
        identifier(workflow_id)
    else:
        identifier(project_id)
    require(not (Path(repo) / 'helixharness.workspace.yaml').exists(), 'platform plugins support single-repository Lite only')
    parsed = urllib.parse.urlparse(endpoint)
    require(parsed.scheme == 'https' or (parsed.scheme == 'http' and parsed.hostname in {'localhost', '127.0.0.1', '::1'}), 'platform endpoint requires HTTPS (loopback HTTP allowed)')
    require(parsed.netloc and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and parsed.path in {'', '/'}, 'endpoint must be origin without credentials')
    binding = {'endpoint': endpoint.rstrip('/')}
    project = request(binding, 'teams/' + team_id + '/workflows/' + workflow_id if workflow_id else 'projects/' + project_id)
    if workflow_id:
        require(project.get('team_id') == team_id and project.get('workflow_id') == workflow_id, 'team workflow identity mismatch')
        project_id = identifier(project.get('project_id'))
        binding.update({'team_id': team_id, 'workflow_id': workflow_id})
    binding['project_id'] = project_id
    require(project.get('project_id' if workflow_id else 'id') == project_id, 'project identity mismatch')
    if 'team_id' in project:
        binding['team_id'] = identifier(project['team_id'])
    return binding


def bind(repo, endpoint, project_id=None, *, team_id=None, workflow_id=None):
    binding = resolve_binding(repo, endpoint, project_id, team_id=team_id, workflow_id=workflow_id)
    from .personal import overlay_path, read_overlay
    from .scopes import project_path
    local = local_binding(repo)
    inherited = project_path(repo).exists() or (local is None and not overlay_path(repo).exists())
    overlay = read_overlay(repo) if inherited else None
    private_root(repo, True)
    if overlay is not None:
        write_json(overlay_path(repo), overlay)
    write_json(repository_binding_path(repo), binding)
    project_path(repo).unlink(missing_ok=True)
    return binding


def workflow_route(binding):
    if binding.get('workflow_id'):
        return 'teams/' + identifier(binding['team_id']) + '/workflows/' + identifier(binding['workflow_id'])
    return 'projects/' + identifier(binding['project_id'])


def registrations(repo):
    from .scopes import global_root, is_global
    shared = repository_binding_path(repo).with_name('local-skills.json')
    old = private_root(repo) / 'local-skills.json'
    require(shared == old or not old.exists(), '旧本机 Skill 登记不再支持，请在工作流页面重新登记。')
    values = {} if is_global(repo) else registrations(global_root())
    if shared.exists():
        values.update(read_json(shared))
    return values


def registration(repo, skill_id, root, entry='SKILL.md', files=None, *, allowed_positions=None):
    identifier(skill_id)
    from .placements import POSITIONS, validate_positions
    if allowed_positions is not None:
        allowed_positions = validate_positions(allowed_positions)
    root = Path(root).expanduser().resolve()
    require(files is None or (entry in files and len(files) == len(set(files))), 'entry must be declared once')
    from .resources import snapshot
    resource = snapshot(root, entry, files)
    private_root(repo, True)
    # Persist only this scope's entries; inherited registrations remain live.
    shared = repository_binding_path(repo).with_name('local-skills.json')
    values = read_json(shared) if shared.exists() else {}
    if allowed_positions is None:
        allowed_positions = validate_positions(values[skill_id]['allowed_positions']) if skill_id in values else list(POSITIONS)
    values[skill_id] = {'root': str(root), 'entry': entry, 'files': files}
    if allowed_positions is not None:
        values[skill_id]['allowed_positions'] = allowed_positions
    write_json(repository_binding_path(repo).with_name('local-skills.json'), values)
    return {'id': skill_id, 'registered': True, 'source_sha256': digest(resource), 'files': list(resource['files'])}


def source_snapshot(repo, source):
    if source['kind'] == 'installed':
        from .installations import source_snapshot as installed_snapshot
        return installed_snapshot(source)
    if source['kind'] == 'package':
        return {key: source[key] for key in ('entry', 'files', 'executables') if key in source}
    if source['kind'] == 'local':
        values = registrations(repo)
        require(source['ref'] in values,
                "local Skill '" + source['ref'] + "' is not registered for this checkout on this machine; "
                "run local-skill register --id " + source['ref'] + " --path <skill-directory> before sync")
        registration = values[source['ref']]
        root, entry, names = Path(registration['root']), registration['entry'], registration['files']
        from .resources import snapshot
        return snapshot(root, entry, names)
    raise PluginError('unsupported plugin source')


def core_method_fingerprints():
    """Explicit execution-engine methods are not remotely replaceable workflow data."""
    root = Path(__file__).resolve().parents[2]
    names = ['scripts/workflow.py', 'scripts/atomic_files.py', 'scripts/git_target.py',
             'skills/tdd/SKILL.md', 'skills/code-review/SKILL.md']
    return {name: hashlib.sha256(safe_path(root, name).read_bytes()).hexdigest() for name in names}


def base_cache(repo):
    from .scopes import global_root, inherits
    if inherits(repo) and read_binding(repo) is not None:
        global_base = base_cache(global_root())
        state = private_root(repo)
        if (state / 'adopted.json').exists():
            adopted = read_json(state / 'adopted.json')
            cached = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
            if cached.get('binding') == read_binding(repo):
                local = _base_cache(repo)
                if local['bundle']['revision'] > global_base['bundle']['revision']:
                    return local
        return global_base
    return _base_cache(repo)


def _base_cache(repo):
    state = private_root(repo)
    adopted = read_json(state / 'adopted.json')
    cache = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
    validate_cache(cache)
    require(cache['bundle']['digest'] == adopted['digest'], 'cached digest pointer mismatch')
    require(cache.get('binding') == read_binding(repo), 'cached platform binding mismatch; sync this workflow first')
    base_digest = cache.get('provenance', {}).get('team_base_digest')
    if base_digest:
        cache = read_json(safe_path(state, 'base-cache/' + base_digest + '.json'))
        validate_cache(cache)
        require(cache['bundle']['digest'] == base_digest, 'team base cache mismatch')
        require(cache.get('binding') == read_binding(repo), 'cached platform binding mismatch; sync this workflow first')
    return cache


def effective_cache(repo, base, overlay=None):
    from .personal import merge, read_overlay
    bundle, provenance = merge(base['bundle'], read_overlay(repo) if overlay is None else overlay)
    from .placements import validate_local_placements
    validate_local_placements(bundle, registrations(repo))
    resources = {}
    for plugin in bundle['plugins']:
        pid = plugin['id']
        resources[pid] = base['resources'][pid] if pid in base['resources'] else source_snapshot(repo, plugin['source'])
    cache = {**base, 'bundle': bundle, 'resources': resources,
             'resource_digests': {k: digest(v) for k, v in resources.items()}, 'provenance': provenance}
    validate_cache(cache)
    return cache


def snapshot_base(repo, binding, bundle):
    validate_bundle(bundle)
    require(bundle['project_id'] == binding['project_id'], 'bundle project mismatch')
    resources = {p['id']: source_snapshot(repo, p['source']) for p in bundle['plugins']}
    cache = {'bundle': bundle, 'resources': resources, 'resource_digests': {k: digest(v) for k, v in resources.items()},
             'core_methods': core_method_fingerprints(), 'binding': binding}
    validate_cache(cache)
    return cache


def sync(repo, *, refresh=False):
    binding = read_binding(repo)
    require(binding is not None, 'repository is not bound; run bind first')
    state = private_root(repo, True)
    bundle = None
    if binding.get('kind') == 'official':
        from .recommendations import official_base
        bundle = official_base(binding)
    elif binding.get('kind') == 'catalog':
        from .catalog import workflow_base
        bundle = workflow_base(binding)
    if bundle is None and refresh:
        version = request(binding, workflow_route(binding) + '/version')
        require(isinstance(version, dict) and set(version) == {'project_id', 'revision', 'digest'}, 'invalid platform version response')
        require(type(version['revision']) is int and version['revision'] > 0 and isinstance(version['digest'], str), 'invalid platform version fields')
        require(version.get('project_id') == binding['project_id'], 'version project mismatch')
        if (state / 'adopted.json').exists():
            adopted = read_json(state / 'adopted.json')
            cached = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
            validate_cache(cached)
            if cached.get('binding') == binding:
                cached = base_cache(repo)
            if cached.get('binding') == binding and cached['bundle']['digest'] == version.get('digest'):
                if cached.get('binding') == binding:
                    bundle = cached['bundle']
                    require(bundle['revision'] == version.get('revision'), 'version revision mismatch')
    if bundle is None:
        bundle = validate_bundle(request(binding, workflow_route(binding) + '/bundle'))
    cache = snapshot_base(repo, binding, bundle)
    effective = effective_cache(repo, cache)
    write_json(state / 'base-cache' / (bundle['digest'] + '.json'), cache)
    cache = effective
    bundle = cache['bundle']
    write_json(state / 'cache' / (bundle['digest'] + '.json'), cache)
    write_json(state / 'adopted.json', {'digest': bundle['digest']})
    return {'revision': bundle['revision'], 'digest': bundle['digest'], 'resources_complete': True}


def feature_state(repo, feature, freeze=True):
    # Use Lite's feature contract (including Unicode) rather than platform identifiers.
    try:
        from workflow import feature_name
    except ImportError:
        from scripts.workflow import feature_name
    feature_name(feature)
    state = private_root(repo)
    locked = safe_path(state, 'features/' + feature + '/plan.json')
    needs_lock = not locked.exists()
    from .execution_policy import is_native_feature, startup_policy
    from .scopes import inherits
    native = is_native_feature(repo, feature)
    require(not (native and not needs_lock), 'conflicting native and workflow feature snapshots')
    if native:
        return None
    policy = startup_policy(repo) if needs_lock else None
    if needs_lock and (inherits(repo) or policy is not None) and any((Path(repo) / 'docs/specs' / stage / feature).exists()
                                            for stage in ('active', 'completed')):
        # A global default must not opt an existing, previously unbound feature in.
        require(not locked.parent.exists(), 'feature plugin lock is missing; restore its frozen plan')
        return None
    if not needs_lock:
        cache = read_json(locked)
    else:
        if policy is not None:
            if not freeze:
                if policy['mode'] == 'native':
                    return None
                require(False, 'feature plugin lock is missing')
            return prepare_feature(repo, feature)
        require(freeze, 'feature plugin lock is missing')
        binding = read_binding(repo)
        if binding is None:
            require(not state.exists() or not any(state.glob('cache/*.json')), 'binding missing with existing plugin state')
            return None
        adopted = read_json(state / 'adopted.json')
        cache = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
        require(cache['bundle']['digest'] == adopted['digest'], 'cached digest pointer mismatch')
        require(cache['bundle']['project_id'] == binding['project_id'], 'cached project mismatch')
        require(cache.get('binding') == binding, 'cached platform binding mismatch; sync this project first')
        cache = effective_cache(repo, base_cache(repo))
        # Validate all resources before making a new feature lock visible.
    validate_cache(cache)
    if needs_lock:
        private_root(repo, True)
        write_json(locked, cache)
    return cache


def validate_cache(cache):
    """Validate the entire snapshot before using it, including offline startup."""
    validate_bundle(cache['bundle'])
    require(all('<!-- helixharness:plugin-execution:resource-agent -->' in body for body in cache['bundle']['workflow']['resources'].values()),
            'workflow uses an incompatible plugin executor; publish and enable the current workflow for new features; existing frozen features require their compatible executor')
    require(cache.get('core_methods') == core_method_fingerprints(), 'frozen feature requires compatible core methods; restore its executor instead of silently changing TDD/review semantics')
    require(set(cache['resources']) == {p['id'] for p in cache['bundle']['plugins']}, 'locked resources incomplete')
    require(cache['resource_digests'] == {k: digest(v) for k, v in cache['resources'].items()}, 'locked resource digest mismatch')
    for plugin in cache['bundle']['plugins']:
        if plugin['source']['kind'] == 'package':
            require(cache['resources'][plugin['id']] == source_snapshot(None, plugin['source']), 'package resource differs from published source')
        if plugin['source']['kind'] == 'installed':
            require(cache['resource_digests'][plugin['id']] == plugin['source']['ref'], 'installed resource digest mismatch')
    from .resources import validate_resource
    for resource in cache['resources'].values():
        validate_resource(resource)


def prepare_feature(repo, feature):
    """Refresh only a new, bound Lite feature; never change an existing feature lock."""
    # Reuse the same feature-name/path validation as the normal snapshot reader.
    try:
        from workflow import feature_name
    except ImportError:
        from scripts.workflow import feature_name
    feature_name(feature)
    state = private_root(repo)
    locked = safe_path(state, 'features/' + feature + '/plan.json')
    existing = any((Path(repo) / 'docs/specs' / stage / feature).exists() for stage in ('active', 'completed'))
    from .execution_policy import freeze_policy, is_native_feature, startup_policy
    if locked.exists() or is_native_feature(repo, feature) or existing:
        return feature_state(repo, feature)
    policy = startup_policy(repo)
    if policy is not None:
        require(not (Path(repo) / 'helixharness.workspace.yaml').exists(), 'workflow plugins support single-repository Lite only')
        private_root(repo, True)
        locked.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with safe_path(locked.parent, 'startup.lock').open('a') as stream:
            acquire(stream)
            if locked.exists() or is_native_feature(repo, feature):
                return feature_state(repo, feature)
            require(not any(p.name != 'startup.lock' for p in locked.parent.iterdir()),
                    'feature plugin lock is missing; restore its frozen plan')
            return freeze_policy(repo, feature, policy)
    if read_binding(repo) is None:
        return feature_state(repo, feature)
    require(not (Path(repo) / 'helixharness.workspace.yaml').exists(), 'workflow plugins support single-repository Lite only')
    private_root(repo, True)
    locked.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with safe_path(locked.parent, 'startup.lock').open('a') as stream:
        acquire(stream)
        if locked.exists():
            return feature_state(repo, feature)
        try:
            synced = sync(repo, refresh=True)
            startup = {'status': 'synced', 'revision': synced['revision']}
        except PlatformUnavailable:
            # Configuration, source, schema and integrity errors do not fall back.
            startup = {'status': 'offline_cache', 'warning': '平台暂时不可达，本需求使用本地缓存；未确认是否存在更新。'}
        binding = read_binding(repo)
        require((state / 'adopted.json').exists(), 'platform unavailable and no complete local cache; reconnect and start the feature again')
        adopted = read_json(state / 'adopted.json')
        cache = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
        validate_cache(cache)
        require(cache.get('binding') == binding, 'cached platform binding mismatch; sync this project first')
        require(cache['bundle']['digest'] == adopted['digest'], 'cached digest pointer mismatch')
        cache = effective_cache(repo, base_cache(repo))
        startup['revision'] = cache['bundle']['revision']
        cache['startup_sync'] = startup
        write_json(locked, cache)
        return cache


def frozen_workflow(repo, feature, stage):
    require(stage in {'propose', 'apply', 'archive'}, 'invalid frozen workflow stage')
    plan = feature_state(repo, feature)
    require(plan is not None, 'frozen workflow requires bound feature')
    content = plan['bundle']['workflow']['resources']['workflows/single/' + stage + '.md']
    target = safe_path(private_root(repo), 'features/' + feature + '/workflow/' + stage + '.md')
    from atomic_files import atomic_write_text
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.exists():
        require(target.read_text(encoding='utf-8') == content, 'frozen workflow body drift')
    else:
        atomic_write_text(target, content, mode=0o600)
    return str(target)
