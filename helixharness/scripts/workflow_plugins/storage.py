"""Private checkout state and immutable source snapshots (no credentials)."""
from __future__ import annotations

from workflow_plugins.file_lock import acquire
import hashlib
import json
import os
import subprocess
import tempfile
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
        ignored = subprocess.run(
            ['git', '-C', str(repo), 'check-ignore', '--quiet', '--no-index',
             '--', '.helixharness/workflow-plugins/'],
            capture_output=True,
        )
        if ignored.returncode == 0:
            return path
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
                "run local-skill register --id " + source['ref'] + " --path <skill-directory> before starting the workflow")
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
    from .profiles import read_library
    from .scopes import global_root, inherits
    source = global_root() if inherits(repo) else repo
    library = read_library(source)
    for profile in library['profiles']:
        if profile['id'] == library['active_id']:
            base = profile['base']
            validate_cache(base)
            require(base['binding'] == read_binding(source), 'saved profile binding mismatch')
            return base
    # Older configurations stored only the adopted cache in their original checkout.
    return _base_cache(source)


def _base_cache(repo):
    state = private_root(repo)
    adopted = read_json(state / 'adopted.json')
    cache = read_json(safe_path(state, 'cache/' + adopted['digest'] + '.json'))
    validate_cache(cache)
    require(cache['bundle']['digest'] == adopted['digest'], 'cached digest pointer mismatch')
    require(cache.get('binding') == read_binding(repo), 'cached workflow differs from the selected local profile')
    base_digest = cache.get('provenance', {}).get('team_base_digest')
    if base_digest:
        cache = read_json(safe_path(state, 'base-cache/' + base_digest + '.json'))
        validate_cache(cache)
        require(cache['bundle']['digest'] == base_digest, 'team base cache mismatch')
        require(cache.get('binding') == read_binding(repo), 'cached workflow differs from the selected local profile')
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
    native = is_native_feature(repo, feature)
    require(not (native and not needs_lock), 'conflicting native and workflow feature snapshots')
    if native:
        return None
    if needs_lock and any((Path(repo) / 'docs/specs' / stage / feature).exists()
                          for stage in ('active', 'completed')):
        # Resume existing native features before consulting settings for new features.
        require(not locked.parent.exists(), 'feature plugin lock is missing; restore its frozen plan')
        return None
    if not needs_lock:
        cache = read_json(locked)
    else:
        policy = startup_policy(repo)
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
        require(cache.get('binding') == binding, 'cached workflow differs from the selected local profile')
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
            'workflow uses an incompatible plugin executor; save a compatible local workflow for new features; existing frozen features require their compatible executor')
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
    """Freeze a new feature from local settings under its startup lock."""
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
    if policy is None and read_binding(repo) is None:
        return feature_state(repo, feature)
    require(not (Path(repo) / 'helixharness.workspace.yaml').exists(), 'workflow plugins support single-repository Lite only')
    private_root(repo, True)
    locked.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with safe_path(locked.parent, 'startup.lock').open('a') as stream:
        acquire(stream)
        if locked.exists() or is_native_feature(repo, feature):
            return feature_state(repo, feature)
        require(not any(p.name != 'startup.lock' for p in locked.parent.iterdir()),
                'feature plugin lock is missing; restore its frozen plan')
        policy = startup_policy(repo)
        return freeze_policy(repo, feature, policy) if policy is not None else feature_state(repo, feature)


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
