"""Choose a local Skill directory without uploading or registering its contents."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .contract import PluginError, input_location, require


def select_path(kind="directory", initial=None) -> str | None:
    """Open a native chooser, passing the starting directory as an argument."""
    require(kind in {"file", "directory"}, "请选择文件或目录。")
    require(sys.platform == 'darwin', '当前系统暂不支持文件选择窗口，请手动填写路径。')
    command = 'choose file' if kind == 'file' else 'choose folder'
    prompt = '选择本地文件' if kind == 'file' else '选择本地目录'
    script = ('on run argv\ntry\nactivate\n'
              f'return POSIX path of ({command} with prompt "{prompt}"'
              + (' default location (POSIX file (item 1 of argv))' if initial else '')
              + ')\non error number -128\nreturn ""\nend try\nend run')
    try:
        result = subprocess.run(['/usr/bin/osascript', '-e', script] + ([str(initial)] if initial else []), capture_output=True,
                                text=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise PluginError('文件选择超时，请重试或手动填写路径。') from exc
    except OSError as exc:
        raise PluginError('无法打开文件选择窗口，请手动填写路径。') from exc
    require(result.returncode == 0, '无法打开文件选择窗口，请手动填写路径。')
    selected = result.stdout.rstrip('\r\n')
    if not selected:
        return None
    path = Path(selected)
    require(path.is_absolute() and (path.is_file() if kind == 'file' else path.is_dir()),
            '请选择一个存在且类型正确的本地文件或目录。')
    return str(path.resolve())


def select_directory() -> str | None:
    """Keep the existing Skill directory picker API."""
    return select_path()


def select_input_path(repo, kind):
    """Return the selected absolute path without reading file contents."""
    from .scopes import is_global
    require(kind in {'file', 'directory'}, '请选择文件或目录。')
    selected = select_path(kind, None if is_global(repo) else Path(repo).resolve())
    if selected is None:
        return None
    path = Path(selected).resolve(strict=True)
    require(path.is_file() if kind == 'file' else path.is_dir(), '所选路径类型不匹配。')
    return input_location(str(path))
