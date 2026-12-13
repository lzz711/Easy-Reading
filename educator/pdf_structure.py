"""Local PDF outline candidates and validated page-to-reading-unit mapping."""
import re
import unicodedata

from educator.book_import import BookImportError, heading

MAX_PDF_FILE = 100 * 1024 * 1024
MAX_PDF_PAGES = 2000
UPLOAD_CHUNK = 2 * 1024 * 1024
PDF_EXTRACTION_VERSION = 2


def extract_outline(reader):
    rows = []

    def walk(items, depth=1):
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
                continue
            try:
                page = reader.get_destination_page_number(item)
                title = heading(str(item.title))
                if title and type(page) is int and 0 <= page < len(reader.pages):
                    rows.append({'title': title, 'page': page + 1, 'level': depth})
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

    try:
        walk(reader.outline)
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return rows


def outline_units(outline, depth, page_count):
    # One PDF page cannot be split reliably using bookmark destinations alone.
    # Prefer its first entry, preserving the root chapter when it shares a page.
    seen, rows = set(), []
    for item in sorted(outline, key=lambda row: (row['page'], row['level'])):
        if item['level'] <= depth and item['page'] not in seen:
            seen.add(item['page'])
            rows.append({'title': item['title'], 'page': item['page']})
    if rows and rows[0]['page'] > 1:
        rows.insert(0, {'title': '封面与开篇', 'page': 1})
    return validate_units(rows, page_count) if rows else []


def validate_units(rows, page_count):
    if not isinstance(rows, list) or not 1 <= len(rows) <= page_count:
        raise BookImportError('目录不能为空，条目数不能超过 PDF 页数。')
    result, previous = [], 0
    for row in rows:
        if not isinstance(row, dict):
            raise BookImportError('目录格式无效，请按“PDF 页码 | 标题”填写。')
        title, page = row.get('title'), row.get('page')
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 140:
            raise BookImportError('每个目录标题需为 1 到 140 个字符。')
        if type(page) is not int or not previous < page <= page_count:
            raise BookImportError('目录页码需为递增且不重复的 PDF 文件页码。')
        result.append({'title': title.strip(), 'page': page})
        previous = page
    if result[0]['page'] != 1:
        raise BookImportError('目录须从 PDF 第 1 页开始，可添加“1 | 封面与开篇”以保留前文。')
    return result


def heading_line(title, page_range, lines):
    def normalized(value):
        value = unicodedata.normalize('NFKC', value).casefold()
        value = re.sub(r'^\s*第[一二三四五六七八九十百零\d]+[章节篇部卷]\s*', '', value)
        value = re.sub(r'^\s*\d+(?:\.\d+)*[.、:]?\s*', '', value)
        return re.sub(r'[^\w]', '', value)
    expected = normalized(title)
    for number in range(page_range['start_line'], page_range['end_line'] + 1):
        if number <= len(lines) and normalized(lines[number - 1]) == expected:
            return number
    return page_range['start_line']


def reading_units(rows, page_lines, source_lines=None):
    validated = validate_units(rows, len(page_lines))
    starts = [heading_line(row['title'], page_lines[row['page'] - 1], source_lines) if source_lines and i else
              page_lines[row['page'] - 1]['start_line'] for i, row in enumerate(validated)]
    result = []
    for i, row in enumerate(validated):
        end_page, end_line = len(page_lines), page_lines[-1]['end_line']
        if i + 1 < len(validated):
            following = validated[i + 1]['page']
            end_line = starts[i + 1] - 1
            end_page = following if starts[i + 1] > page_lines[following - 1]['start_line'] else following - 1
        result.append(dict(id=i + 1, title=row['title'], short_title=row['title'], start_line=starts[i],
                           end_line=end_line, pdf_start_page=row['page'], pdf_end_page=end_page,
                           boundary_method='heading' if starts[i] > page_lines[row['page'] - 1]['start_line'] else 'page'))
    return result


def infer_headings(pages):
    """Conservative fallback candidates, explicitly labelled and editable in UI."""
    found, seen = [], set()
    pattern = re.compile(r'^(?:第[一二三四五六七八九十百零\d]+[章节篇部卷]|\d+(?:\.\d+){0,2}\s+)[^\n]{1,75}$')
    for page in pages:
        for line in page['text'].splitlines()[:8]:
            title = heading(line)
            if pattern.match(title) and title not in seen and not re.search(r'\.{3,}|…|[.·]\s*[.·]', title):
                seen.add(title)
                level = min(2, title.split()[0].count('.') + 1) if title[0].isdigit() else 1
                found.append({'title': title, 'page': page['number'], 'level': level})
                break
    return found
