"""Checkout discovery for local execution history, separate from shared configuration."""
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

from .contract import PluginError, digest
from .scopes import global_root, is_global
from .storage import read_json, write_json


def register_execution_project(repo):
    """Index a running checkout without changing its workflow or lifecycle evidence."""
    root = Path(repo).resolve()
    if is_global(root):
        return
    # One atomic file per checkout avoids lost updates between concurrent projects.
    target = global_root() / 'execution-projects' / (digest(str(root)) + '.json')
    entry = {'repo_root': str(root)}
    try:
        if target.is_file() and not target.is_symlink():
            try:
                if read_json(target) == entry:
                    return
            except PluginError:
                pass  # Replace an unreadable or malformed stale entry atomically.
        write_json(target, entry)
    except (OSError, PluginError) as exc:
        # History discovery must never become a workflow gate.
        print(f'执行记录目录登记失败（{target}）：{exc}。当前工作流继续执行。', file=sys.stderr)


def execution_roots(repo):
    """Read known checkouts without scanning the filesystem or merging worktrees."""
    from .local_config import recent_projects
    roots = [str(Path(repo).resolve()), *recent_projects()]
    warnings = []
    for folder, field in (('execution-projects', 'repo_root'), ('projects', 'repo_roots')):
        for path in sorted((global_root() / folder).glob('*.json')):
            try:
                value = read_json(path)[field]
                values = [value] if field == 'repo_root' else value
                if not isinstance(values, list) or not all(isinstance(p, str) and Path(p).is_absolute() for p in values):
                    raise ValueError('invalid execution directory')
                roots.extend(values)
            except (PluginError, OSError, ValueError, KeyError, TypeError):
                warnings.append('有一条项目索引无法读取，其他执行记录仍可查看。')
    result = set()
    for value in roots:
        root = Path(value).resolve()
        if is_global(root):
            continue
        if root.is_dir():
            result.add(root)
        else:
            warnings.append('执行记录所在工作区当前不可用：' + str(root))
    return sorted(result), warnings


def git_value(repo, *args):
    try:
        result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, timeout=3)
        return result.stdout.strip() if result.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        return ''


def repository_info(repo):
    """Group clones/worktrees by origin, or by common Git directory without a remote."""
    remote = git_value(repo, 'remote', 'get-url', 'origin')
    identity, name = '', ''
    if remote:
        scp = re.fullmatch(r'(?:[^/@:]+@)?([^/:]+):(.+)', remote) if '://' not in remote else None
        try:
            parsed = urlsplit('ssh://' + scp[1] + '/' + scp[2] if scp else remote)
            if parsed.hostname:
                host = parsed.hostname.lower()
                if parsed.port and parsed.port not in (22, 80, 443):
                    host += ':' + str(parsed.port)
                path = parsed.path.strip('/').removesuffix('.git')
                identity, name = host + '/' + path, host + '/' + path
            elif parsed.scheme in ('', 'file'):
                origin = (Path(repo) / parsed.path).resolve()
                identity, name = str(origin), origin.name.removesuffix('.git')
        except ValueError:
            pass  # An invalid remote must not hide local execution records.
    if not identity:
        common = git_value(repo, 'rev-parse', '--git-common-dir')
        common_path = (Path(repo) / common).resolve() if common else Path(repo).resolve()
        identity = str(common_path)
        name = common_path.parent.name if common_path.name == '.git' else Path(repo).name
    branch = git_value(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    return {'id': digest(identity), 'name': name, 'branch': branch}
