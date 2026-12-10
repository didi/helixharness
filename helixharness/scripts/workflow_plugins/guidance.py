"""Evidence-based next steps and trigger suggestions; inspection never executes work."""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

from .adapters import HOSTS, command_entry
from .contract import require
from .storage import feature_state, private_root, safe_path

ERRORS = (OSError, ValueError, KeyError, TypeError)


def _probe(cache: dict, key: str, action) -> str | None:
    if key not in cache:
        try:
            action()
            cache[key] = None
        except ERRORS as exc:
            cache[key] = str(exc)[:350]
    return cache[key]


def binding_preconditions(repo, feature: str, plan: dict, binding: dict, host: str,
                          *, cache: dict | None = None) -> dict:
    """Shared by explicit invocation and suggestions; inspect, never run prerequisites."""
    from workflow import archive_preflight, completed_archive_preflight, validate_tasks

    from .adapters import agent_dependency_check
    from .revalidation import status as revalidation_status
    from .runtime import gates_flow, inspection, plugin_for, prerequisite_receipt, resolve_inputs, slot_boundary, stage_gate_receipt

    cache = cache if cache is not None else {}
    blockers, warnings, manual_dependencies = [], [], []
    def add(code, message, detail=None):
        blockers.append({'code': code, 'message': message, **({'detail': detail} if detail else {})})

    with inspection():
        steps = plan['bundle']['workflow']['steps']
        position = next(i for i, step in enumerate(steps) if step['id'] == binding['slot'])
        preceding = {s['id'] for s in steps[:position] if s['kind'] == 'core'}
        completed = safe_path(repo, 'docs/specs/completed/' + feature).exists()
        if 'archive' in preceding:
            error = _probe(cache, 'archive', lambda: completed_archive_preflight(Path(repo), feature))
            if error:
                add('archive_incomplete', '需先完成归档并验证归档证据：' + error)
        elif completed:
            add('archived', '需求已归档，此归档前插件不能再执行。')
        elif 'apply.finalize' in preceding:
            error = _probe(cache, 'apply', lambda: archive_preflight(Path(repo), feature,
                           plugin_core='apply.finalize', allow_review_acceptance=False))
            if error:
                add('apply_incomplete', '需先完成 Apply 的测试、评审与完成检查：' + error)
        elif 'propose' in preceding:
            error = _probe(cache, 'propose', lambda: validate_tasks(Path(repo), feature, 'apply'))
            if error:
                add('propose_incomplete', '需求或任务尚未就绪：' + error)
        if 'apply.final_tests' in preceding and 'archive' not in preceding:
            try:
                validation = revalidation_status(repo, feature, write_request=False)
                if not validation['ready']:
                    add(validation['action'], '请先判断变更对本需求的影响。' if validation['action'] == 'assess_relevance'
                        else '代码变更后尚未完成核心补验，请重新测试和评审。')
            except ERRORS:
                add('revalidation_invalid', '补验记录不可验证，请先检查原始记录。')
        earlier = plan['bundle']['bindings'][:plan['bundle']['bindings'].index(binding)]
        for producer in earlier:
            if gates_flow(producer):
                try:
                    core = slot_boundary(steps[position])[1]
                    ready = stage_gate_receipt(repo, feature, plan, producer, core) is not None
                except ERRORS:
                    ready = False
                if not ready:
                    add('automatic_prerequisite', '必需前置插件「' + plugin_for(plan, producer)['name']
                        + '」尚无有效通过结果：' + producer['id'])
        # Inspect each binding separately so all missing material dependencies are visible.
        plugin = plugin_for(plan, binding)
        for name, ref in binding['inputs'].items():
            try:
                if 'artifact' in ref:
                    producer = None
                    source_id = ref['artifact'].rsplit('.', 1)[0]
                    producer = next(b for b in earlier if b['id'] == source_id)
                    if producer.get('trigger') == 'manual':
                        manual_dependencies.append(source_id)
                    require(prerequisite_receipt(repo, feature, plan, binding, producer) is not None,
                            'upstream artifact invalid: ' + source_id)
                # resolve_inputs validates schemas, content and artifact lineage as the executor does.
            except (StopIteration, *ERRORS) as exc:
                label = plugin_for(plan, producer)['name'] if producer is not None else source_id
                add('input_dependency', '输入「' + name + '」需要前置插件「' + label
                    + '」的有效产物；该前置结果尚未通过或已失效。', str(exc)[:300])
        if not any(b['code'] == 'input_dependency' for b in blockers):
            try:
                resolve_inputs(repo, feature, plan, binding)
            except ERRORS as exc:
                add('inputs', '输入材料尚不可用：' + str(exc)[:350])
        dependency_check = agent_dependency_check(plugin, host)
    return {'ready': not blockers, 'blockers': blockers, 'warnings': warnings,
            'manual_dependencies': sorted(set(manual_dependencies)), 'dependency_check': dependency_check}


def trigger_suggestion(plugin: dict, binding: dict, status: str, readiness: dict) -> dict:
    """Conservative rules over declared capabilities and evidence, never a mode mutation."""
    configured = binding.get('trigger', 'auto')
    reasons = []
    if status in {'failed', 'blocked', 'unknown', 'invalid', 'stale'}:
        reasons.append('上次结果未通过或已失效，建议先判断原因，再明确重试。')
    if plugin['permissions']['write_project']:
        reasons.append('插件声明可修改项目代码，建议在需要修改时主动调用。')
    if plugin['permissions']['network'] or any(ref.get('context') == 'environment' for ref in binding['inputs'].values()):
        reasons.append('插件涉及网络或外部环境，建议确认环境后主动调用。')
    if readiness['warnings']:
        reasons.append('依赖尚需当前 AI 会话确认，建议先人工判断。')
    adapter = plugin.get('adapter', {})
    known_check = (adapter.get('kind') == 'agent-receipt' and adapter.get('version') == 2
        and not adapter.get('require_artifacts') and status == 'passed')
    if readiness.get('manual_dependencies'):
        reasons.append('依赖手动插件的产物，建议保持手动调用，避免间接强制执行上游。')
    if reasons:
        mode = 'manual'
    elif known_check and binding['required'] and not readiness['blockers']:
        mode = 'auto'
        reasons.append('这是阶段与输入已就绪的必需只读检查，适合随流程自动执行；工具可用性仍由 AI 在调用时核实。')
    else:
        mode = configured
        reasons.append('保留自动触发，依赖满足后随原流程执行。' if mode == 'auto' else
                       '保留按需调用；只有需要其结果时执行，不必为推进主流程调用。')
    if status == 'passed':
        reasons.append('已有有效结果，无需重复执行；需要刷新结果时再明确选择重新执行。')
    if readiness['blockers']:
        reasons.insert(0, '先补齐前置依赖；切换触发方式不能绕过依赖检查。')
    return {'configured': configured, 'recommended': mode, 'change_suggested': mode != configured,
            'reasons': reasons, 'applies_to': 'future_configuration', 'automatic_change': False}


def workflow_command(repo, feature, host, *args):
    script = Path(__file__).resolve().parents[1] / 'workflow_plugins_cli.py'
    argv = [sys.executable, str(script), '--repo-root', str(repo), *args, '--feature', feature, '--host', host]
    if os.name == 'nt':
        return '& ' + ' '.join("'" + value.replace("'", "''") + "'" for value in argv)
    return shlex.join(argv)


def archive_next_steps(repo, feature, host, plan):
    """Display recorded completion without repeating execution checks during archive."""
    from .runtime import latest, plugin_for, post_archive_slot
    plugins = []
    for binding in plan['bundle']['bindings'] if plan else []:
        receipt = latest(repo, feature, binding['id'])
        following = post_archive_slot(plan, binding['slot'])
        mode = binding.get('trigger', 'auto')
        plugins.append({'binding_id': binding['id'], 'name': plugin_for(plan, binding)['name'],
                        'trigger': mode, 'required': binding['required'], 'slot': binding['slot'],
                        'status': receipt['status'] if receipt else 'not_triggered',
                        'post_archive': following,
                        'command': workflow_command(repo, feature, host, 'run-plugin', '--binding', binding['id'])
                        if following and mode == 'manual' else None})
    pending = [p for p in plugins if p['post_archive'] and p['trigger'] == 'auto' and p['status'] != 'passed']
    completed = safe_path(repo, 'docs/specs/completed/' + feature).is_dir()
    primary = {'kind': 'complete' if completed else 'archive',
               'label': '核心流程已归档，无需继续核心步骤' if completed else '继续完成归档',
               'reason': '归档沿用已确认的执行结果，不重新校验插件输入或产物。', 'command': None}
    if pending:
        primary = {'kind': 'automatic_plugin', 'label': '归档后插件尚未完成',
                   'reason': '、'.join(p['name'] + ': ' + p['status'] for p in pending),
                   'command': workflow_command(repo, feature, host, 'after-core', '--core', 'archive')}
    return {'schema_version': 1, 'feature': feature, 'host': host, 'primary': primary,
            'manual_plugins': [p for p in plugins if p['trigger'] == 'manual'],
            'automatic_plugins': [p for p in plugins if p['trigger'] == 'auto'],
            'notice': '这里只展示执行状态；调用归档后插件时再检查其执行所需条件。',
            'instruction': '展示实际完成状态，不重新执行归档前插件。'}


def next_steps(repo, feature: str, host: str = 'codex', *, archive=False) -> dict:
    """Return a read-only snapshot. Advice is never authority to run a manual plugin."""
    from workflow import archive_preflight, feature_name, validate_tasks

    from .revalidation import status as revalidation_status
    from .runtime import checked_receipt, inspection, latest, plugin_for, stage_gate_receipt

    require(host in HOSTS, 'unsupported execution host')
    feature_name(feature)
    repo = Path(repo).resolve()
    with inspection():
        cache = {}
        plan_path = safe_path(private_root(repo), 'features/' + feature + '/plan.json')
        plan = feature_state(repo, feature, freeze=False) if plan_path.exists() else None
        if archive or safe_path(repo, 'docs/specs/completed/' + feature).exists():
            return archive_next_steps(repo, feature, host, plan)
        core = 'propose'
        if not _probe(cache, 'propose', lambda: validate_tasks(Path(repo), feature, 'apply')):
            core = 'apply.implementation' if _probe(cache, 'apply', lambda: archive_preflight(
                Path(repo), feature, plugin_core='apply.finalize', allow_review_acceptance=False)) else 'archive'
        plugins = []
        if plan:
            for binding in plan['bundle']['bindings']:
                readiness = binding_preconditions(repo, feature, plan, binding, host, cache=cache)
                status = 'not_triggered'
                try:
                    receipt = latest(repo, feature, binding['id'])
                    if receipt:
                        receipt = checked_receipt(repo, receipt)
                        status = receipt['status']
                        if status == 'passed' and stage_gate_receipt(
                                repo, feature, plan, binding, core, consume_context=True) is None:
                            status = 'stale'
                except ERRORS:
                    status = 'invalid'
                plugin = plugin_for(plan, binding)
                suggestion = trigger_suggestion(plugin, binding, status, readiness)
                consumers = [b['id'] for b in plan['bundle']['bindings'] if b.get('trigger', 'auto') == 'auto'
                             and any(ref.get('artifact', '').rsplit('.', 1)[0] == binding['id'] for ref in b['inputs'].values())]
                if suggestion['change_suggested'] and suggestion['recommended'] == 'manual' and consumers:
                    suggestion['reasons'].append('切换前需同步调整依赖其输出的自动插件：' + '、'.join(consumers))
                mode = binding.get('trigger', 'auto')
                plugins.append({'binding_id': binding['id'], 'name': plugin['name'], 'trigger': mode,
                                'status': status, 'required': binding['required'], 'slot': binding['slot'], **readiness,
                                'suggestion': suggestion,
                                'command': workflow_command(repo, feature, host, 'run-plugin', '--binding', binding['id'])
                                if mode == 'manual' and readiness['ready'] else None})
        validation = revalidation_status(repo, feature, write_request=False)
        if validation.get('action') == 'assess_relevance':
            primary = {'kind': 'assess_relevance', 'label': '先判断评审后变更是否影响本需求',
                       'reason': '对照实际差异、验收条件及依赖检查影响范围。',
                       'command': f"{command_entry(host, 'apply')} {feature}"}
        elif not validation['ready']:
            primary = {'kind': 'revalidate', 'label': '先完成最终测试和独立评审补验',
                       'reason': '插件修改过代码，旧验证结论不能直接用于归档。',
                       'command': f"{command_entry(host, 'apply')} {feature}"}
        else:
            error = _probe(cache, 'propose', lambda: validate_tasks(Path(repo), feature, 'apply'))
            if error:
                primary = {'kind': 'propose', 'label': '先补齐需求和任务', 'reason': error,
                           'command': f"{command_entry(host, 'propose')} {feature}"}
            else:
                error = _probe(cache, 'apply', lambda: archive_preflight(Path(repo), feature,
                               plugin_core='apply.finalize', allow_review_acceptance=False))
                primary = {'kind': 'apply' if error else 'archive',
                           'label': '继续实现、测试与评审' if error else '下一步：归档',
                           'reason': ('Apply 完成证据尚未就绪：' + error) if error else 'Apply 的完成证据已通过核对；手动插件不影响继续。',
                           'command': f"{command_entry(host, 'apply' if error else 'archive')} {feature}"}
        # A completed core may still have unfinished automatic extensions.
        pending = [p for p in plugins if p['trigger'] == 'auto' and p['status'] != 'passed'
                   and (p['required'] or p['status'] in {'not_triggered', 'stale', 'awaiting_agent'})
                   and not any(b['code'] in {'propose_incomplete', 'apply_incomplete', 'archive_incomplete', 'archived'}
                               for b in p['blockers'])]
        if pending and primary['kind'] not in {'assess_relevance', 'revalidate', 'propose', 'blocked'}:
            first = pending[0]
            step = next(s for s in plan['bundle']['workflow']['steps'] if s['id'] == first['slot'])
            resume = (workflow_command(repo, feature, host, 'after-core', '--core', step['after'])
                      if step.get('after') in {'propose', 'apply.finalize', 'archive'} else primary['command'])
            primary = {'kind': 'automatic_plugin', 'label': '先处理自动插件「' + first['name'] + '」',
                       'reason': '按当前配置仍有自动步骤未完成。' + ('请先处理失败或缺失依赖，再继续原阶段。' if first['blockers'] or first['status'] in {'failed', 'blocked', 'invalid', 'unknown'} else '继续原阶段会按配置执行；建议不会替你启动它。'),
                       'command': resume}
        manual = [p for p in plugins if p['trigger'] == 'manual']
        return {'schema_version': 1, 'feature': feature, 'host': host, 'primary': primary,
                'manual_plugins': manual, 'automatic_plugins': [p for p in plugins if p['trigger'] == 'auto'],
                'notice': '建议仅供判断，不改变已冻结配置，不自动执行手动插件；实际调用时再次检查依赖。',
                'instruction': '向用户说明 primary，并列出可选手动插件、未满足的依赖及触发建议。不要把建议当作执行授权。'}


def safe_next_steps(repo, feature: str, host: str = 'codex', *, archive=False) -> dict:
    try:
        return next_steps(repo, feature, host, archive=archive)
    except Exception as exc:
        # Advice is auxiliary: unexpected inspection errors must not replace execution results.
        reason = str(exc)[:350] if isinstance(exc, ERRORS) else type(exc).__name__
        return {'schema_version': 1, 'feature': feature, 'host': host,
                'primary': {'kind': 'unknown', 'label': '暂时无法确认下一步',
                            'reason': '请检查需求与冻结记录：' + reason, 'command': None},
                'manual_plugins': [], 'automatic_plugins': [],
                'notice': '提示读取失败不改变已有执行结果，也不会启动插件。'}


def attach_guidance(result: dict, repo, feature: str, host: str, *, archive=False) -> dict:
    return {**result, 'guidance': safe_next_steps(repo, feature, host, archive=archive)}
