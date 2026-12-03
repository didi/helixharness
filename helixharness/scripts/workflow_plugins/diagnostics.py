"""Read-only local readiness and isolated, sample-only current-agent trials."""
from __future__ import annotations

import copy
import subprocess
import sys
import uuid
from pathlib import Path

from .adapters import agent_dependency_check
from .contract import PluginError, digest, identifier, require, validate
from .storage import (
    base_cache,
    effective_cache,
    private_root,
    read_binding,
    read_json,
    repository_binding_path,
    safe_path,
    source_snapshot,
    validate_cache,
    write_json,
)


def doctor(repo, host='codex'):
    """Inspect local setup without network calls, repairs, uploads or feature locks."""
    require(host in ('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), 'unsupported execution host')
    result = {'ready': False, 'status': 'unbound', 'host': host,
              'paths': {'state': str(private_root(repo)), 'binding': str(repository_binding_path(repo))},
              'plugins': [], 'warnings': [], 'network_checked': False}
    try:
        if read_binding(repo) is None:
            result['next_action'] = 'bind a team workflow and sync its bundle'
            return result
        base = base_cache(repo)
        cache = effective_cache(repo, base)
        result.update({'base_digest': base['bundle']['digest'], 'effective_digest': cache['bundle']['digest'],
                       'revision': base['bundle']['revision']})
        for plugin in cache['bundle']['plugins']:
            readiness = agent_dependency_check(plugin, host)
            item = {'plugin_id': plugin['id'], 'source_kind': plugin['source']['kind'],
                    'snapshot_sha256': cache['resource_digests'][plugin['id']],
                    'snapshot_status': 'ready', 'dependency_check': readiness}
            if plugin['source']['kind'] == 'local':
                try:
                    current = source_snapshot(repo, plugin['source'])
                    item['local_source_status'] = 'ready' if digest(current) == item['snapshot_sha256'] else 'changed'
                except (PluginError, OSError, ValueError):
                    item['local_source_status'] = 'unavailable'
                if item['local_source_status'] != 'ready':
                    result['warnings'].append({'plugin_id': plugin['id'], 'code': 'local_source_' + item['local_source_status'],
                                               'message': 'Cached source remains frozen; verify local registration before the next sync.'})
            result['plugins'].append(item)
        result.update({'status': 'ready', 'ready': True, 'dependencies_verified': False,
                       'next_action': '配置与资源已就绪；工具依赖由 AI 按 Skill 在实际执行时核实，无需配置依赖 JSON。'})
    except (PluginError, OSError, ValueError, KeyError, TypeError) as exc:
        result.update({'status': 'invalid', 'error': str(exc)[:500],
                       'next_action': 'inspect the local binding, cache and personal overlay; sync explicitly after fixing them'})
    return result


def _sample_inputs(path, schema):
    if path is None:
        values = {}
    else:
        path = Path(path)
        require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 8 * 1024 * 1024,
                'sample input file must be a regular JSON file of at most 8 MiB')
        values = read_json(path)
    validate(values, schema, 'trial sample inputs')
    return values


def _git(repo, *args):
    completed = subprocess.run(['git', '-C', str(repo), '-c', 'core.hooksPath=/dev/null', *args],
                               capture_output=True, text=True)
    require(completed.returncode == 0, 'cannot initialize isolated trial Git repository')


def prepare_trial(repo, binding_id, host='codex', inputs_file=None):
    """Prepare one frozen Skill against explicit samples, never business feature state.

    The empty scratch repository contains no copied source, credentials or active
    specs. Sample values replace input references only in this private trial plan.
    The current agent must execute the returned request; preparation is not a pass.
    """
    identifier(binding_id)
    require(host in ('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), 'unsupported execution host')
    cache = effective_cache(repo, base_cache(repo))
    binding = next((b for b in cache['bundle']['bindings'] if b['id'] == binding_id), None)
    require(binding is not None, 'unknown trial binding')
    plugin = next(p for p in cache['bundle']['plugins'] if p['id'] == binding['plugin_id'])
    samples = _sample_inputs(inputs_file, plugin['inputs'])
    dependency_check = agent_dependency_check(plugin, host)

    trial_binding = copy.deepcopy(binding)
    trial_binding['inputs'] = {name: {'literal': value} for name, value in samples.items()}
    # Reserved human evidence still follows its normal explicit context path.
    if 'manual_results' in samples:
        trial_binding['inputs']['manual_results'] = {'context': 'manual_results'}
    bundle = copy.deepcopy(cache['bundle'])
    bundle['plugins'], bundle['bindings'] = [copy.deepcopy(plugin)], [trial_binding]
    bundle['digest'] = digest({k: v for k, v in bundle.items() if k != 'digest'})
    plan = {'bundle': bundle, 'resources': {plugin['id']: copy.deepcopy(cache['resources'][plugin['id']])},
            'resource_digests': {plugin['id']: cache['resource_digests'][plugin['id']]},
            'core_methods': cache['core_methods'],
            'trial': {'sample_only': True, 'source_bundle_digest': cache['bundle']['digest'],
                      'source_binding_id': binding_id, 'sample_sha256': digest(samples)}}
    validate_cache(plan)
    trial_id = uuid.uuid4().hex
    trial_root = safe_path(private_root(repo), 'trials/' + trial_id)
    trial_repo = trial_root / 'repo'
    trial_repo.mkdir(parents=True, mode=0o700)
    _git(trial_repo, 'init', '-q')
    _git(trial_repo, '-c', 'user.name=HelixHarness Trial', '-c', 'user.email=trial@localhost',
         '-c', 'commit.gpgsign=false', 'commit', '--allow-empty', '-qm', 'Isolated plugin sample trial')
    state = private_root(trial_repo, True)
    feature = 'plugin-trial'
    write_json(safe_path(state, 'features/' + feature + '/plan.json'), plan)
    if 'manual_results' in samples:
        write_json(safe_path(state, 'features/' + feature + '/manual-results.json'), samples['manual_results'])
    write_json(trial_root / 'trial.json', {'trial_id': trial_id, 'trial_repo': str(trial_repo), **plan['trial']})
    from .runtime import agent_handoff, prepare_agent_binding
    receipt = prepare_agent_binding(trial_repo, feature, plan, trial_binding, host)
    result = {'trial': True, 'trial_id': trial_id, 'trial_repo': str(trial_repo), 'feature': feature,
              'binding_id': binding_id, 'ready': False, 'status': receipt['status'], 'dependency_check': dependency_check,
              'limitations': ['Sample inputs only; no business repository files were copied.',
                              'This receipt cannot satisfy an active business feature or prove its workflow passed.']}
    if receipt['status'] != 'awaiting_agent':
        result.update({'action': 'blocked', 'error': receipt.get('error'), 'next_action': 'resolve trial preparation error'})
        return result
    result.update(agent_handoff(trial_repo, feature, receipt))
    cli = [sys.executable, str(Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'), '--repo-root', str(trial_repo)]
    identity = ['--feature', feature, '--binding', binding_id, '--attempt', receipt['attempt_id'], '--request-id', receipt['request_id']]
    result['submit_command'] = cli + ['submit-result'] + identity + ['--file', result['result_file']]
    if plugin.get('adapter'):
        result['collect_command'] = cli + ['collect-result'] + identity
    result['next_action'] = 'execute the frozen request in the trial repository, then collect or submit its actual result'
    return result
