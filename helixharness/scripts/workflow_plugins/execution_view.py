"""Read-only local execution and artifact metadata; never run gates or open artifact content."""
from __future__ import annotations

from workflow_plugins.file_lock import acquire
import json
import shlex
from datetime import datetime, timezone
from pathlib import Path

from .attempt_storage import attempt_directory, binding_labels, receipt_paths
from .contract import PluginError, digest, relative, require
from .scopes import is_global
from .storage import filesystem_path, private_root, read_json, safe_path, write_json

STATUSES = {'completed', 'in_progress', 'failed', 'blocked', 'pending', 'unknown',
            'awaiting_agent', 'passed', 'missing', 'invalid', 'archived'}
PHASES = ('propose', 'apply', 'archive')
CORE_NAMES = {'propose': '需求确认', 'apply.implementation': 'TDD 实现',
              'apply.final_tests': '最终测试', 'apply.review': '独立评审',
              'apply.finalize': '验证报告与完成检查', 'archive': '归档'}


def text(value):
    return value[:160] if isinstance(value, str) else ''


def records(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def timestamp(value):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            parsed = datetime.fromtimestamp(value, timezone.utc)
        else:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return ''


def read_metadata(repo, relative, limit=16 * 1024 * 1024):
    path = safe_path(repo, relative)
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('metadata too large')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError('metadata must be an object')
    return value


def header(repo, relative):
    """Read only bounded frontmatter, excluding requirement and report bodies."""
    allowed = {'status', 'workflow_variant', 'standards_verdict', 'spec_verdict'}
    result, section = {}, ''
    try:
        with safe_path(repo, relative).open(encoding='utf-8') as stream:
            if stream.readline(1024).strip() != '---':
                return result
            for _ in range(100):
                line = stream.readline(1024)
                if not line or line.strip() == '---':
                    break
                if ':' not in line:
                    continue
                key, value = line.strip().split(':', 1)
                if not line.startswith(' '):
                    section = key if not value.strip() else ''
                target = 'stage_trace.' + key if section == 'stage_trace' and line.startswith(' ') else key
                if target in allowed or target in {'stage_trace.' + phase for phase in PHASES}:
                    result[target] = value.strip().strip('\"\'')[:40]
    except (OSError, ValueError, PluginError):
        pass
    return result


def artifact_view(path, name, kind='file'):
    """Inspect availability only; never open artifact content or claim content validity."""
    result = {'name': text(name), 'path': str(path), 'kind': kind, 'availability': 'unavailable'}
    try:
        if path.is_symlink() or any(parent.is_symlink() for parent in path.parents):
            return result
        result['availability'] = 'present' if (path.is_dir() if kind == 'directory' else path.is_file()) else 'missing'
    except OSError:
        pass
    return result


def output_view(repo, path, receipt):
    """Expose only hash-matched, structured check/artifact metadata from controller outputs."""
    result = {'check': 'unknown', 'artifacts': [], 'output_state': 'unrecorded'}
    if not receipt.get('outputs_sha256'):
        return result
    try:
        outputs = read_metadata(repo, path.relative_to(repo).as_posix(), 4 * 1024 * 1024)
        if digest(outputs) != receipt.get('outputs_sha256'):
            raise ValueError('output digest mismatch')
        result['output_state'] = 'recorded'
        if outputs.get('check') in ('pass', 'fail', 'unknown', 'not_applicable'):
            result['check'] = outputs['check']
        for value in records(outputs.get('artifacts')):
            raw = value.get('path')
            if not isinstance(raw, str) or not Path(raw).is_absolute() or value.get('kind') not in ('file', 'directory'):
                continue
            target = Path(raw)
            # Do not inspect credentials or execution-control material even if misdeclared as an artifact.
            if ('..' in target.parts or '.git' in target.parts or any(part.startswith('.env') for part in target.parts)
                    or '.helixharness' in target.parts and 'work' not in target.parts):
                continue
            result['artifacts'].append(artifact_view(target, value.get('name'), value['kind']))
    except (OSError, ValueError, PluginError):
        result['output_state'] = 'invalid'
    return result


def attempts(repo, base, binding, bundle_digest):
    result = []
    repo = filesystem_path(repo)
    root = safe_path(repo, base)
    for number, path in enumerate(receipt_paths(root, binding), 1):
        item = {'id': path.parent.name, 'status': 'invalid', 'started_at': '', 'ended_at': '',
                'execution_status': 'unknown', 'check': 'unknown', 'artifacts': [], 'output_state': 'unrecorded',
                'attempt_number': number, 'directory': str(path.parent)}
        try:
            receipt = read_metadata(repo, path.relative_to(repo).as_posix(), 1024 * 1024)
            if (receipt.get('binding_id') != binding or attempt_directory(root, receipt) != path.parent
                    or not bundle_digest or receipt.get('bundle_digest') != bundle_digest):
                raise ValueError('receipt identity mismatch')
            item['id'] = receipt['attempt_id']
            if type(receipt.get('attempt_number')) is int and receipt['attempt_number'] > 0:
                item['attempt_number'] = receipt['attempt_number']
            status = text(receipt.get('status'))
            item.update(status=status if status in STATUSES else 'unknown',
                        started_at=timestamp(receipt.get('created_at')))
            execution = receipt.get('execution') if isinstance(receipt.get('execution'), dict) else {}
            item['execution_status'] = execution.get('status') if execution.get('status') in ('completed', 'error', 'unknown') else 'unknown'
            item.update(output_view(repo, path.with_name('outputs.json'), receipt))
        except (OSError, ValueError, PluginError):
            pass
        result.append(item)
    return result


def phase_records(repo, feature):
    result = {phase: [] for phase in PHASES}
    warnings = []
    try:
        ledger = read_metadata(repo, 'docs/eval/' + feature + '/eval-log.json')
        for entry in records(ledger.get('entries')):
            phase = {'requirement': 'propose', 'coding': 'apply', 'archive': 'archive'}.get(text(entry.get('stage_kind')))
            if phase is None:
                continue
            status = text(entry.get('status'))
            result[phase].append({'id': text(entry.get('entry_id')), 'status': status if status in STATUSES else 'unknown',
                                  'started_at': timestamp(entry.get('started_at')),
                                  'ended_at': timestamp(entry.get('ended_at')) if status != 'in_progress' else ''})
    except FileNotFoundError:
        pass
    except (OSError, ValueError, PluginError):
        warnings.append('阶段统计记录不可读取')
    return result, warnings


def feature_view(repo, feature):
    phase_history, warnings = phase_records(repo, feature)
    completed = safe_path(repo, 'docs/specs/completed/' + feature).is_dir()
    spec_base = 'docs/specs/' + ('completed/' if completed else 'active/') + feature
    spec = header(repo, spec_base + '/spec.md')
    report = header(repo, spec_base + '/verify-report.md')
    tasks = header(repo, spec_base + '/tasks.md')
    phase_states = {phase: phase_history[phase][-1]['status'] if phase_history[phase] else 'missing' for phase in PHASES}
    # Metadata can supplement disabled telemetry, but never erase a later observed failure.
    for phase in PHASES:
        if not phase_history[phase] and report.get('stage_trace.' + phase) in STATUSES:
            phase_states[phase] = report['stage_trace.' + phase]
    if not phase_history['propose'] and phase_states['propose'] == 'missing':
        phase_states['propose'] = 'completed' if spec.get('status') in {'ready', 'implementing', 'implemented', 'completed'} else 'in_progress' if spec else 'missing'
    if not phase_history['apply'] and phase_states['apply'] == 'missing':
        phase_states['apply'] = 'completed' if spec.get('status') in {'implemented', 'completed'} else 'in_progress' if spec.get('status') == 'implementing' else 'missing'
    if completed and spec.get('status') == 'completed':
        phase_states['archive'] = 'completed'
    phases = [{'id': phase, 'status': phase_states[phase], 'attempts': phase_history[phase]} for phase in PHASES]
    base = '.helixharness/workflow-plugins/features/' + feature
    nodes, workflow, revision, plan_available = [], '', None, False
    workflow_id = 'native-lite'
    core_artifacts = {
        'propose': ['spec.md', 'tasks.md'], 'apply.implementation': ['tasks.md'],
        'apply.finalize': ['verify-report.md'], 'archive': ['spec.md', 'tasks.md', 'verify-report.md'],
    }

    def core_node(sid, status):
        artifacts = [artifact_view(safe_path(repo, spec_base + '/' + name), name) for name in core_artifacts.get(sid, [])]
        return {'id': sid, 'name': CORE_NAMES.get(sid, sid), 'kind': 'core', 'status': status,
                'attempts': [], 'source': '阶段汇总 / 工件状态', 'phase': sid.split('.')[0],
                'check': 'unknown', 'artifacts': artifacts, 'output_state': 'recorded'}

    try:
        plan = read_metadata(repo, base + '/plan.json')
        bundle = plan.get('bundle')
        if not isinstance(bundle, dict) or not isinstance(bundle.get('workflow'), dict) or not isinstance(bundle.get('bindings'), list):
            raise ValueError('invalid frozen plan')
        workflow_metadata = plan.get('execution_profile') or bundle['workflow']
        if not isinstance(workflow_metadata, dict):
            raise ValueError('invalid execution workflow metadata')
        workflow = text(workflow_metadata.get('name')) or text(workflow_metadata.get('id'))
        workflow_id = text(workflow_metadata.get('id'))
        revision = bundle.get('revision') if type(bundle.get('revision')) is int else None
        plugins = {text(item.get('id')): text(item.get('name')) for item in records(bundle.get('plugins'))}
        previous_phase = 'propose'
        for step in records(bundle['workflow'].get('steps')):
            sid = text(step.get('id'))
            if step.get('kind') == 'core':
                phase = sid.split('.')[0]
                previous_phase = phase
                status = phase_states.get(phase, 'missing') if sid in {'propose', 'apply.finalize', 'archive'} else 'missing'
                if sid == 'apply.implementation' and tasks.get('status') == 'completed':
                    status = 'completed'
                if sid == 'apply.review' and report.get('standards_verdict') == report.get('spec_verdict') == 'APPROVE':
                    status = 'completed'
                if (sid == 'apply.final_tests' and phase_states['apply'] == 'completed'
                        and spec.get('status') in {'implemented', 'completed'}
                        and tasks.get('status') == 'completed'
                        and report.get('standards_verdict') == report.get('spec_verdict') == 'APPROVE'):
                    status = 'completed'
                nodes.append(core_node(sid, status))
                continue
            anchor = text(step.get('before')) or text(step.get('after')) or sid
            phase = anchor.split('.')[0] if anchor.split('.')[0] in PHASES else previous_phase
            bindings = [item for item in records(bundle.get('bindings')) if item.get('slot') == sid]
            if not bindings and step.get('independent'):
                nodes.append({'id': sid, 'name': text(step.get('name')) or sid, 'kind': 'stage',
                              'status': 'missing', 'attempts': [], 'source': '未配置插件', 'phase': phase,
                              'check': 'unknown', 'artifacts': [], 'output_state': 'unrecorded'})
            for binding in bindings:
                bid = text(binding.get('id'))
                history = attempts(repo, base, bid, text(bundle.get('digest')))
                manual = binding.get('trigger') == 'manual'
                callable_here = manual and (not completed or step.get('after') == 'archive')
                invocation = {}
                if callable_here:
                    script = Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'
                    for host in ('codex', 'claude-code', 'cursor', 'qoder', 'opencode'):
                        invocation[host] = shlex.join(['python3', str(script), '--repo-root', str(repo),
                                                      'run-plugin', '--feature', feature, '--binding', bid, '--host', host])
                nodes.append({'id': bid, 'name': plugins.get(text(binding.get('plugin_id'))) or bid,
                              **binding_labels(bundle, binding),
                              'kind': 'plugin', 'slot': text(step.get('name')) or sid,
                              'required': binding.get('required') is True and not manual, 'trigger': 'manual' if manual else 'auto',
                              'manual_invocations': invocation, 'attempts': history,
                              'status': history[-1]['status'] if history else 'not_triggered' if manual else 'missing', 'source': '本地执行收据',
                              'phase': phase, 'check': history[-1]['check'] if history else 'unknown',
                              'artifacts': history[-1]['artifacts'] if history else [],
                              'output_state': history[-1]['output_state'] if history else 'unrecorded',
                              'execution_status': history[-1]['execution_status'] if history else 'unknown'})
        plan_available = True
    except FileNotFoundError:
        pass
    except (OSError, ValueError, PluginError, TypeError):
        warnings.append('冻结流程或插件记录不可读取')
    if not nodes:
        nodes = [core_node(sid, phase_states[phase]) for sid, phase in
                 (('propose', 'propose'), ('apply.finalize', 'apply'), ('archive', 'archive'))]
    phase_statuses = list(phase_states.values())
    if completed and spec.get('status') == 'completed':
        state = 'archived'
    elif 'failed' in phase_statuses:
        state = 'failed'
    elif 'blocked' in phase_statuses:
        state = 'blocked'
    elif any(value != 'missing' for value in phase_statuses):
        state = 'in_progress'
    else:
        state = 'unknown'
    attention = any(node['kind'] == 'plugin' and (
        node.get('required') and node['status'] in {'failed', 'blocked', 'pending', 'unknown', 'invalid'}
        or node['output_state'] == 'invalid' or node['check'] == 'fail'
        or any(artifact['availability'] != 'present' for artifact in node['artifacts'])) for node in nodes)
    times = [entry[key] for group in [*phase_history.values(), *[node['attempts'] for node in nodes]]
             for entry in group for key in ('started_at', 'ended_at') if entry.get(key)]
    return {'feature': feature, 'status': state, 'phases': phases, 'nodes': nodes, 'workflow': workflow,
            'workflow_id': workflow_id,
            'revision': revision, 'plan_available': plan_available, 'attention': attention,
            'updated_at': max(times, default=''), 'warnings': warnings}


def deleted_features(repo):
    """Read the reversible, checkout-local list removal index."""
    path = safe_path(repo, '.helixharness/workflow-plugins/execution-trash.json')
    if not path.exists():
        return set()
    require(path.stat().st_size <= 1024 * 1024, '执行回收站索引过大。')
    value = read_json(path)
    require(isinstance(value, dict) and isinstance(value.get('features'), list)
            and all(isinstance(name, str) for name in value['features']), '执行回收站索引不可读取。')
    return set(value['features'])


def set_execution_deleted(repo, feature, deleted):
    """Move a list entry to/from trash without altering any lifecycle evidence."""
    repo = Path(repo).resolve()
    require(not is_global(repo), '请先选择项目。')
    relative(feature)
    require(len(Path(feature).parts) == 1 and type(deleted) is bool, '无效的记录操作。')
    require(any(safe_path(repo, root + '/' + feature).is_dir() for root in
                ('docs/specs/active', 'docs/specs/completed', 'docs/eval', '.helixharness/workflow-plugins/features')),
            '需求记录已不存在，请刷新。')
    root = private_root(repo, create=True)
    with safe_path(root, '.execution-records.lock').open('a') as lock:
        acquire(lock)
        names = deleted_features(repo)
        names.add(feature) if deleted else names.discard(feature)
        write_json(safe_path(root, 'execution-trash.json'), {'version': 1, 'features': sorted(names)})
    return {'feature': feature, 'deleted': deleted, 'repo_root': str(repo)}


def execution_view(repo):
    """Return current checkout records only; global configuration is not a run scope."""
    repo = Path(repo).resolve()
    if is_global(repo):
        return {'scope': 'global', 'runs': [], 'hint': '请在上方更改适用项目，选择要查看执行记录的项目。'}
    features, warnings = set(), []
    for directory in ('docs/specs/active', 'docs/specs/completed', 'docs/eval', '.helixharness/workflow-plugins/features'):
        try:
            folder = safe_path(repo, directory)
            if folder.is_dir():
                features.update(path.name for path in folder.iterdir() if not path.is_symlink() and path.is_dir())
        except (OSError, PluginError):
            warnings.append('部分执行记录目录不可读取')
    removed = deleted_features(repo)
    runs = []
    for feature in sorted(features):
        try:
            runs.append({**feature_view(repo, feature), 'deleted': feature in removed})
        except (OSError, ValueError, PluginError):
            warnings.append('部分需求记录不可读取')
    return {'scope': 'project', 'project': repo.name, 'repo_root': str(repo),
            'runs': sorted(runs, key=lambda run: (run['updated_at'], run['feature']), reverse=True),
            'warnings': list(dict.fromkeys(warnings))}


def execution_directory(repo):
    """Aggregate explicitly known projects, preserving project-qualified identity."""
    from .execution_projects import execution_roots, repository_info
    roots, warnings = execution_roots(repo)
    runs, projects, repositories = [], [], {}
    for root in roots:
        try:
            value = execution_view(root)
            info = repository_info(root)
            label = info['name']
            projects.append({'repo_root': str(root), 'name': label, 'repository_id': info['id']})
            if value['runs']:
                repositories[info['id']] = {'id': info['id'], 'name': label}
            warnings.extend(value.get('warnings', []))
            for run in value['runs']:
                runs.append({**run, 'repo_root': str(root), 'project': label,
                             'repository_id': info['id'], 'branch': info['branch'],
                             'key': json.dumps([str(root), run['feature']], ensure_ascii=False)})
        except (OSError, PluginError, ValueError):
            warnings.append('此项目的执行记录暂不可读取：' + str(root))
    return {'scope': 'all', 'projects': projects, 'repositories': sorted(repositories.values(), key=lambda r: r['name']),
            'runs': sorted(runs, key=lambda r: (r['updated_at'], r['repo_root'], r['feature']), reverse=True),
            'warnings': list(dict.fromkeys(warnings))}
