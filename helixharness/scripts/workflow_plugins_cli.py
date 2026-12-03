#!/usr/bin/env python3
"""Local Lite workflow plugins. Configuration is fetched; execution stays local."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from cli_stdio import configure_utf8_stdio
from source_binding import guard_source

from workflow_plugins.contract import BEFORE_CORES, CORE, PluginError
from workflow_plugins.runtime import (
    after_core,
    before_core,
    check,
    environment,
    manual_results,
    run_plugin,
    run_slot,
    submit_result,
)
from workflow_plugins.storage import (
    bind,
    feature_state,
    private_root,
    read_binding,
    registration,
    source_snapshot,
    sync,
)


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('--repo-root', help='执行目标仓库；configure 不填时编辑个人全局配置')
    commands = result.add_subparsers(dest='command', required=True)
    item = commands.add_parser('bind')
    item.add_argument('--endpoint', required=True)
    item.add_argument('--project-id')
    item.add_argument('--team-id')
    item.add_argument('--workflow-id')
    commands.add_parser('sync')
    item = commands.add_parser('configure', help='打开本地个人工作流配置页面')
    item.add_argument('--no-browser', action='store_true')
    item.add_argument('--port', type=int, default=0)
    item = commands.add_parser('doctor', help='只读检查本机工作流与 Skill 依赖')
    item.add_argument('--host', choices=('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), default='codex')
    item = commands.add_parser('test-plugin', help='在隔离临时仓库生成单插件试运行请求')
    item.add_argument('--binding', required=True)
    item.add_argument('--host', choices=('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), default='codex')
    item.add_argument('--inputs-file')
    item = commands.add_parser('next-steps', help='只读查看下一步、手动插件依赖和触发建议')
    item.add_argument('--feature', required=True)
    item.add_argument('--host', choices=('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), default='codex')
    item = commands.add_parser('run-plugin', help='主动调用一个手动插件；先检查阶段和输入依赖，不执行其他插件')
    item.add_argument('--feature', required=True)
    item.add_argument('--binding', required=True)
    item.add_argument('--host', choices=('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), required=True)
    item.add_argument('--retry', action='store_true')
    item = commands.add_parser('verification-run')
    item.add_argument('--feature', required=True)
    item.add_argument('--command-json', required=True)
    item = commands.add_parser('revalidation-status')
    item.add_argument('--feature', required=True)
    item = commands.add_parser('collect-result')
    for name in ('feature', 'binding', 'attempt', 'request-id'):
        item.add_argument('--' + name, required=True)
    item = commands.add_parser('submit-result')
    for name in ('feature', 'binding', 'attempt', 'request-id', 'file'):
        item.add_argument('--' + name, required=True)
    item = commands.add_parser('manual-results')
    item.add_argument('--feature', required=True)
    item.add_argument('--file', required=True)
    item = commands.add_parser('environment')
    item.add_argument('--feature', required=True)
    item.add_argument('--file', required=True)
    item = commands.add_parser('plugin-config', help='补齐当前需求的插件参数，然后继续原流程边界')
    item.add_argument('--feature', required=True)
    item.add_argument('--binding', required=True)
    item.add_argument('--parameters-file', required=True)
    item = commands.add_parser('status')
    item.add_argument('--feature')
    item = commands.add_parser('local-skill')
    children = item.add_subparsers(dest='skill_command', required=True)
    register = children.add_parser('register')
    register.add_argument('--id', required=True)
    register.add_argument('--path', required=True)
    register.add_argument('--entry', default='SKILL.md')
    register.add_argument('--file', action='append', dest='files')
    register.add_argument('--allow-position', action='append', dest='allowed_positions',
                          help='允许的阶段边界，如 after:propose；可重复指定，省略时为新登记显式选择全部六个位置')
    checking = children.add_parser('check')
    checking.add_argument('--id', required=True)
    for name in ('run-slot', 'before-core', 'after-core', 'archive-check', 'freeze'):
        item = commands.add_parser(name)
        item.add_argument('--feature', required=True)
        if name in {'run-slot', 'before-core', 'after-core'}:
            item.add_argument('--host', choices=('codex', 'claude-code', 'cursor', 'qoder', 'opencode'), required=True)
            item.add_argument('--retry', nargs='?', const=True, metavar='BINDING_ID')
        if name == 'run-slot':
            item.add_argument('--slot', required=True)
        if name in {'before-core', 'archive-check'}:
            item.add_argument('--core', choices=BEFORE_CORES if name == 'before-core' else CORE,
                              default='archive', required=name == 'before-core')
        if name == 'after-core':
            item.add_argument('--core', choices=('propose', 'apply.finalize', 'archive'), required=True)
    return result


def main(argv=None):
    configure_utf8_stdio()
    guard_source(Path(__file__).resolve().parents[1])
    command_parser = parser()
    args = command_parser.parse_args(argv)
    if args.command != 'configure' and not args.repo_root:
        command_parser.error('--repo-root is required for execution commands')
    repo = Path(args.repo_root).expanduser().resolve() if args.repo_root else None
    try:
        if args.command == 'bind':
            value = bind(repo, args.endpoint, args.project_id, team_id=args.team_id, workflow_id=args.workflow_id)
        elif args.command == 'configure':
            from workflow_plugins.local_config import configure
            value = configure(repo, args.port, args.no_browser)
        elif args.command == 'doctor':
            from workflow_plugins.diagnostics import doctor
            value = doctor(repo, args.host)
        elif args.command == 'test-plugin':
            from workflow_plugins.diagnostics import prepare_trial
            value = prepare_trial(repo, args.binding, args.host, args.inputs_file)
        elif args.command == 'verification-run':
            from workflow_plugins.revalidation import run_verification
            value = run_verification(repo, args.feature, json.loads(args.command_json))
        elif args.command == 'revalidation-status':
            from workflow_plugins.revalidation import status
            value = status(repo, args.feature)
        elif args.command == 'collect-result':
            from workflow_plugins.runtime import collect_adapter_result
            value = collect_adapter_result(repo, args.feature, args.binding, args.attempt, args.request_id)
        elif args.command == 'manual-results':
            value = manual_results(repo, args.feature, args.file)
        elif args.command == 'environment':
            value = environment(repo, args.feature, args.file)
        elif args.command == 'plugin-config':
            from workflow_plugins.plugin_configuration import configure
            with open(args.parameters_file, encoding='utf-8') as stream:
                supplied = json.load(stream)
            value = configure(repo, args.feature, args.binding, supplied)
        elif args.command == 'sync':
            value = sync(repo)
        elif args.command == 'local-skill':
            if args.skill_command == 'register':
                value = registration(repo, args.id, args.path, args.entry, args.files,
                                     allowed_positions=args.allowed_positions)
            else:
                from workflow_plugins.contract import digest
                snapshot = source_snapshot(repo, {'kind': 'local', 'ref': args.id})
                value = {'id': args.id, 'valid': True, 'source_sha256': digest(snapshot), 'files': list(snapshot['files'])}
        elif args.command == 'submit-result':
            value = submit_result(repo, args.feature, args.binding, args.attempt, args.request_id, args.file)
        elif args.command == 'next-steps':
            from workflow_plugins.guidance import safe_next_steps
            value = {'ready': True, 'guidance': safe_next_steps(repo, args.feature, args.host)}
        elif args.command == 'run-plugin':
            value = run_plugin(repo, args.feature, args.binding, args.host, retry=args.retry)
        elif args.command == 'run-slot':
            value = run_slot(repo, args.feature, args.slot, args.host, retry=args.retry)
        elif args.command == 'before-core':
            value = before_core(repo, args.feature, args.core, args.host, retry=args.retry)
        elif args.command == 'after-core':
            value = after_core(repo, args.feature, args.core, args.host, retry=args.retry)
        elif args.command == 'archive-check':
            value = check(repo, args.feature, args.core)
        elif args.command == 'freeze':
            plan = feature_state(repo, args.feature)
            value = {'enabled': plan is not None, 'digest': plan['bundle']['digest'] if plan else None}
        elif args.feature:
            value = check(repo, args.feature)
        else:
            state = private_root(repo)
            binding = read_binding(repo)
            value = {'bound': binding is not None,
                     'binding': binding,
                     'cached': (state / 'adopted.json').exists()}
        print(json.dumps(value, ensure_ascii=False, sort_keys=True))
        if value.get('action') in {'execute_skill', 'revalidate_core', 'configure_plugin', 'plugin_configured'}:
            return 0  # A handoff is pending work, not a stage pass or execution failure.
        if value.get('action') == 'result_recorded':
            return 0 if value['status'] in {'passed', 'failed', 'unknown', 'pending'} else 2
        return 0 if value.get('ready', True) else 2
    except (PluginError, OSError, ValueError, KeyError, TypeError) as exc:
        value = {'ready': False, 'error': str(exc)}
        if args.command in {'run-plugin', 'after-core'}:
            from workflow_plugins.guidance import attach_guidance
            value = attach_guidance(value, repo, args.feature, args.host)
        print(json.dumps(value, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
