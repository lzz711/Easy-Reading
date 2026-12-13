"""Opt-in book lookup through the official WeRead Agent gateway."""

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from educator.book_import import BookImportError
from pipeline_utils import atomic_text


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def reader_link(value):
    if isinstance(value, str):
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.netloc == 'weread.qq.com':
            return value
    return None


def save_api_key(path, value):
    key = value.strip() if isinstance(value, str) else ''
    if not re.fullmatch(r'wrk-[!-~]{1,252}', key):
        raise BookImportError('请输入完整的微信读书 API Key，以 wrk- 开头。')
    atomic_text(path, key + '\n')


def gateway(operation, fields, key_path):
    try:
        key = key_path.read_text(encoding='utf-8').strip()
    except FileNotFoundError:
        key = os.environ.get('WEREAD_API_KEY', '').strip()
    if not key:
        return 'unconfigured', {}
    request = Request('https://i.weread.qq.com/api/agent/gateway', method='POST', headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
    }, data=json.dumps({'api_name': operation, 'skill_version': '1.0.6', **fields}, ensure_ascii=False).encode('utf-8'))
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            data = json.loads(response.read(1024 * 1024))
        if not isinstance(data, dict) or data.get('errcode', 0):
            return 'unavailable', {}
        return 'ok', data
    except HTTPError as error:
        error.close()
        return ('unauthorized' if error.code in (401, 403) else 'unavailable'), {}
    except (URLError, OSError, ValueError, AttributeError, TypeError):
        return 'unavailable', {}


def search_books(query, key_path):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 140:
        raise BookImportError('请输入有效的书名。')
    query = query.strip()
    status, data = gateway('/store/search', {'keyword': query, 'context': query, 'scope': 10}, key_path)
    if status != 'ok':
        return {'status': status, 'books': []}
    try:
        books, seen = [], set()
        for group in data.get('results', []):
            for item in group.get('books', []):
                info = item.get('bookInfo', {})
                url = reader_link(info.get('readerLink')) or reader_link(info.get('deepLink'))
                title = info.get('title')
                if not url or url in seen or info.get('soldout') or not isinstance(title, str) or not title.strip():
                    continue
                book = {'title': title[:140], 'author': str(info.get('author') or '')[:140], 'url': url}
                books.append(book)
                seen.add(url)
        return {'status': 'ok', 'books': books[:15]}
    except (ValueError, AttributeError, TypeError):
        return {'status': 'unavailable', 'books': []}
