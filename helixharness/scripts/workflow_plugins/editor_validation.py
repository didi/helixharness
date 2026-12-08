"""Read-only checks for a saved workflow; never execute its plugins."""
from datetime import datetime
from pathlib import Path

from .contract import PluginError


def trial_prompts(repo, profile_id, name):
    feature = 'workflow-check-' + datetime.now().strftime('%Y%m%d-%H%M%S')
    requirement = f'{feature}-requirement.md'
    args = f'{feature} {requirement} --loop'
    common = (f'请验证我已保存的 HelixHarness 工作流「{name}」（配置目录：{Path(repo).resolve()}，'
              f'工作流 ID：{profile_id}）。\n'
              '先读取该配置，在独立测试副本中启用相同工作流。测试副本须有独立 Git 元数据和配置，'
              '不要修改原项目、切换原项目工作流或重写已有执行记录。若需要实际业务项目而当前是全局配置，请先让我指定。\n'
              '选择一个最小且有明确断言的本地测试任务；需要外部凭据、付费调用或业务环境时先说明并等待确认。'
              f'将选定的任务和验收断言写入测试副本根目录的 {requirement}。\n')
    result = {}
    for host, label, entry in (
        ('codex', 'Codex', '/helix:propose'),
        ('claude-code', 'Claude Code', '/helix:propose'),
        ('opencode', 'OpenCode', '/helix:propose'),
        ('pi', 'Pi', '/helix:propose'),
        ('qoder', 'Qoder', '调用 HelixHarness 的 helix:propose Skill，传入参数：'),
        ('cursor', 'Cursor', '/helix-propose'),
    ):
        prompt = (common + f'在测试副本根目录使用 {label} 执行：\n{entry} {args}\n'
                  '按插件要求真实执行，保留失败、重试与产物，不伪造通过记录。完成后将测试项目登记到工作流页面，'
                  '报告每个节点的执行结果、阻塞原因与证据路径。')
        result[host] = {'label': label, 'prompt': prompt}
    return result


def check_workflow(repo, profile_id):
    from .personal import merge, validate_independent_additions
    from .profiles import candidate
    from .storage import source_snapshot

    checks = []
    try:
        base, overlay, profile = candidate(repo, profile_id)
        bundle, _ = merge(base['bundle'], overlay)
        validate_independent_additions(bundle, overlay)
    except (PluginError, OSError, ValueError, KeyError) as exc:
        return {'passed': False, 'checks': [{'status': 'error', 'name': '流程配置', 'detail': str(exc)}],
                'trial_prompt': '', 'trial_prompts': {}, 'executed': False}
    checks.append({'status': 'pass', 'name': '流程结构与依赖', 'detail': '核心步骤、插件位置、输入输出和依赖关系有效。'})
    for plugin in bundle['plugins']:
        try:
            source_snapshot(repo, plugin['source'])
            checks.append({'status': 'pass', 'name': plugin['name'], 'detail': 'Skill 资源可读取，固定版本资源校验通过。'})
        except (PluginError, OSError, ValueError, KeyError) as exc:
            checks.append({'status': 'error', 'name': plugin['name'], 'detail': str(exc)})
    names = {p['id']: p['name'] for p in bundle['plugins']}
    for binding in bundle['bindings']:
        for name, ref in binding['inputs'].items():
            kind = next((key for key in ('file_path', 'directory') if key in ref), None)
            if kind:
                path = Path(ref[kind]).expanduser()
                path = path if path.is_absolute() else Path(repo) / path
                present = path.is_file() if kind == 'file_path' else path.is_dir()
                checks.append({'status': 'pass' if present else 'warning',
                               'name': names[binding['plugin_id']] + ' · ' + name,
                               'detail': '输入路径存在。' if present else '输入路径尚不存在，试跑前请准备：' + str(path)})
    checks.append({'status': 'info', 'name': '真实执行仍需验证',
                   'detail': '本次没有调用模型或 Skill。工具权限、外部服务、实际产物和通过结论，需要在试跑时验证。'})
    passed = not any(c['status'] == 'error' for c in checks)
    prompts = trial_prompts(repo, profile_id, profile['name']) if passed else {}
    return {'passed': passed, 'profile_name': profile['name'], 'checks': checks, 'trial_prompts': prompts,
            'trial_prompt': prompts['codex']['prompt'] if passed else '', 'executed': False,
            'plugin_count': len(bundle['plugins']), 'repo_root': str(Path(repo).resolve())}
