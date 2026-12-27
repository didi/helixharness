"""Import a read-only Feishu requirement snapshot and its embedded images."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from .contract import PluginError, require

DOCUMENT_URL = re.compile(r'https://(?:[a-zA-Z0-9-]+\.)?(?:feishu\.cn|larksuite\.com)/(?:docx|wiki)/[a-zA-Z0-9]+/?')
EMBEDDED_IMAGE = re.compile(
    r'(!\[[^\n]*?\]\()https://(?:feishu\.cn|larksuite\.com)/file/([a-zA-Z0-9]+)(?:\?[^\s)]*)?(\))'
)
IMAGE_TYPES = {'image/png', 'image/jpeg', 'image/webp', 'image/gif'}


def document_url(value):
    error = '请输入飞书文档或知识库页面的 HTTPS 链接。'
    require(isinstance(value, str) and len(value) <= 2048, error)
    try:
        parts = urlsplit(value.strip())
    except ValueError as exc:
        raise PluginError(error) from exc
    clean_url = parts._replace(query='', fragment='').geturl()
    require(bool(DOCUMENT_URL.fullmatch(clean_url)), error)
    return clean_url


def run_lark(directory, *args, error, deadline):
    env = dict(os.environ, LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1', LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')
    remaining = deadline - monotonic()
    require(remaining > 0, '读取飞书超时，请重试。')
    try:
        result = subprocess.run(['lark-cli', 'docs', *args, '--as', 'user'], cwd=directory,
                                env=env, capture_output=True, timeout=min(30, remaining))
    except FileNotFoundError as exc:
        raise PluginError('未找到 lark-cli，请先安装飞书 CLI 并授权文档只读访问。') from exc
    except subprocess.TimeoutExpired as exc:
        raise PluginError('读取飞书超时，请重试。') from exc
    try:
        response = json.loads(result.stdout)
    except (UnicodeError, ValueError) as exc:
        raise PluginError(error) from exc
    require(isinstance(response, dict), error)
    if (response.get('error') or {}).get('type') == 'authentication':
        raise PluginError('飞书授权不可用，请先在本机重新授权 lark-cli，再提交需求。')
    require(result.returncode == 0 and response.get('ok') is True and isinstance(response.get('data'), dict), error)
    return response['data']


def import_document(url, directory, validate_text):
    deadline = monotonic() + 90
    data = run_lark(directory, '+fetch', '--doc', url, '--doc-format', 'markdown',
                    error='飞书文档读取失败，请检查链接和当前账号的查看权限。', deadline=deadline)
    document = data.get('document') or {}
    content = document.get('content')
    validate_text(content, 128 * 1024, '飞书文档正文')
    tokens = list(dict.fromkeys(match[2] for match in EMBEDDED_IMAGE.finditer(content)))
    images = {}
    if tokens:
        (directory / 'assets').mkdir()
    for index, token in enumerate(tokens, 1):
        filename = f'assets/image-{index:02d}'
        error = f'飞书文档第 {index} 张内嵌图片读取失败，请检查查看权限或重试。'
        asset = run_lark(directory, '+media-preview', '--token', token, '--output', './' + filename,
                         error=error, deadline=deadline)
        saved = asset.get('saved_path')
        require(isinstance(saved, str), error)
        path = Path(saved).resolve()
        require(path.parent == (directory / 'assets').resolve() and path.stem == f'image-{index:02d}'
                and asset.get('content_type') in IMAGE_TYPES and path.is_file(), error)
        images[token] = path.relative_to(directory.resolve()).as_posix()
    content = EMBEDDED_IMAGE.sub(lambda match: match[1] + images[match[2]] + match[3], content)
    return f'> 飞书文档来源：{url}\n\n{content}'
