"""Skill requirements and bounded reading of unified Agent receipts."""
from __future__ import annotations

import json
import math
import os
import stat

from .contract import relative, require

MAX_OUTPUT_BYTES = 1024 * 1024
HOSTS = {
    'codex': 'Codex', 'claude-code': 'Claude Code', 'opencode': 'OpenCode',
    'qoder': 'Qoder', 'cursor': 'Cursor', 'antigravity': 'Antigravity', 'pi': 'Pi',
}


def command_entry(host, command):
    prefix = '/helix-' if host in ('cursor', 'antigravity') else '/helix:'
    return prefix + command


def validate_requirements(plugin):
    require('requirements' not in plugin, '旧 requirements 配置不再支持；工具依赖由当前 Agent 按 Skill 核实。')
    return {}


DEPENDENCY_INSTRUCTIONS = (
    '执行 Skill 的业务操作前，先读取冻结的入口和相关说明，从 Skill 内容识别所需命令、MCP、环境和权限，'
    '在当前 AI 会话中做最小必要的可用性核实；没有声明工具清单也必须检查，不能据此认定依赖已就绪。'
    '工具可用后才继续调用；若缺少工具、环境、权限或无法确认，停止受影响的操作，'
    '提交 execution_status=unknown、check=unknown，在 summary 写明缺少什么、已核实的事实及下一步，不能虚构 pass。'
    '不得仅为通过检查自行安装依赖或提升权限；沿用当前宿主和用户已有授权。'
)


def agent_dependency_check(plugin, host):
    """Tool readiness belongs to the executing agent, never to an absent JSON declaration."""
    require(isinstance(host, str) and host in HOSTS, 'unsupported execution host')
    return {'mode': 'agent', 'status': 'unknown', 'verified': False,
            'message': '工具、MCP、环境和权限由 AI 按 Skill 在执行时检查，无需额外配置 JSON。',
            'instructions': DEPENDENCY_INSTRUCTIONS}


def validate_adapter(plugin):
    """Only built-in plugins may use their fixed native output contract."""
    validate_requirements(plugin)
    source = plugin.get('source')
    require(isinstance(source, dict), 'invalid source')
    from .result_protocol import validate_contract
    return validate_contract(plugin)


def _read_output(root, name):
    """Open every work-relative path component without following symlinks."""
    relative(name)
    require(not root.is_symlink(), 'symlink work root rejected')
    if os.name == 'nt':
        from .storage import safe_path
        path = safe_path(root, name)
        before = path.lstat()
        require(stat.S_ISREG(before.st_mode), 'adapter output must be a regular file')
        with path.open('rb') as stream:
            require(os.path.samestat(before, os.fstat(stream.fileno())), 'adapter output changed')
            data = stream.read(MAX_OUTPUT_BYTES + 1)
        require(len(data) <= MAX_OUTPUT_BYTES, 'adapter output exceeds byte limit')
        return data.decode('utf-8'), len(data)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = name.split('/')
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(descriptor, 'rb') as stream:
            require(stat.S_ISREG(os.fstat(stream.fileno()).st_mode), 'adapter output must be regular file')
            data = stream.read(MAX_OUTPUT_BYTES + 1)
        require(len(data) <= MAX_OUTPUT_BYTES, 'adapter output exceeds byte limit')
        return data.decode('utf-8'), len(data)
    finally:
        os.close(directory)


def _json(text):
    def reject_constant(value):
        raise ValueError('nonfinite JSON value')

    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result

    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise ValueError('nonfinite JSON value')
        return value

    return json.loads(text, parse_constant=reject_constant, parse_float=finite_float, object_pairs_hook=object_pairs)
