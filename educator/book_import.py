"""Local book-to-Markdown adapters. No model calls, external fetches, or OCR."""
import base64
from dataclasses import dataclass
from html.parser import HTMLParser
from io import BytesIO
import json
from pathlib import Path
import posixpath
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET
from zipfile import ZipFile, BadZipFile

MAX_FILE = 25 * 1024 * 1024
MAX_TEXT = 6 * 1024 * 1024
MAX_EXPANDED = 64 * 1024 * 1024
SUPPORTED = {".md", ".txt", ".pdf", ".epub", ".docx"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class BookImportError(ValueError):
    """Only deliberately user-safe messages leave the conversion boundary."""


@dataclass
class ImportedBook:
    text: str
    info: dict


def generation_mode(value):
    if value not in ('manual', 'on_open'):
        raise BookImportError('请选择有效的章节生成方式。')
    return value


def worker_command(module, arguments):
    if sys.platform == "win32" and getattr(sys, "_base_executable", sys.executable) != sys.executable:
        return [sys._base_executable, "-c", "import runpy,sys;sys.path[:]= " + repr(sys.path) + f";runpy.run_module({module!r},run_name='__main__')", *arguments]
    return [sys.executable, "-m", module, *arguments]


def heading(text):
    return re.sub(r"\s+", " ", text).strip().lstrip("# ")[:140]


def decode_text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "gb18030"]
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            if "\x00" not in text:
                return text.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            pass
    raise BookImportError("文本编码无法识别，请另存为 UTF-8 后重试。")


def xml(data):
    # No DTD/entities are needed for these document parts, including UTF-16 XML.
    normalized = data.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in normalized or b"<!ENTITY" in normalized:
        raise BookImportError("文件包含不支持的 XML 声明，请使用标准 EPUB 或 DOCX 文件。")
    return ET.fromstring(data)


class Archive:
    def __init__(self, data):
        self.zip = ZipFile(BytesIO(data))
        infos = self.zip.infolist()
        self.names = {item.filename for item in infos}
        if len(infos) > 3000 or sum(item.file_size for item in infos) > MAX_EXPANDED:
            self.zip.close()
            raise BookImportError("文件解压后过大或条目过多，请拆分书籍后导入。")
        if len(self.names) != len(infos) or any(item.flag_bits & 1 for item in infos):
            self.zip.close()
            raise BookImportError("压缩文档存在重复条目或已加密，请提供未加密的标准文件。")

    def read(self, name):
        if name not in self.names or self.zip.getinfo(name).file_size > MAX_TEXT:
            raise BookImportError("文档结构不完整或单个章节过大，请重新导出或拆分。")
        return self.zip.read(name)

    def close(self):
        self.zip.close()


def member_path(base, href):
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or "\\" in href:
        raise BookImportError("EPUB 阅读顺序包含外部或无效资源，无法在本地导入。")
    name = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(parts.path)))
    if name.startswith(("/", "../")) or name in {".", ".."}:
        raise BookImportError("EPUB 内部资源路径无效。")
    return name


class BookHTML(HTMLParser):
    """Extract readable blocks, ignoring active/hidden document elements."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], []

    def handle_starttag(self, tag, attrs):
        if self.skip:
            self.skip.append(tag) if tag not in {"br", "img", "meta", "link", "hr", "input"} else None
            return
        attributes = dict(attrs)
        if tag in {"head", "script", "style", "svg", "noscript", "nav"} or "hidden" in attributes or attributes.get("aria-hidden") == "true":
            self.skip.append(tag)
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * min(6, int(tag[1]) + 2) + " ")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in {"p", "div", "section", "article", "blockquote", "table", "tr"}:
            self.parts.append("\n\n")
        elif tag in {"br", "hr"}:
            self.parts.append("\n")
        elif tag in {"td", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.skip:
            if tag in self.skip:
                self.skip = self.skip[:len(self.skip) - 1 - self.skip[::-1].index(tag)]
            return
        if tag in {"p", "div", "section", "article", "blockquote", "li", "tr"} or re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(re.sub(r"\s+", " ", data))

    def text(self):
        return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", "".join(self.parts)).strip()


def extract_epub(data, fallback_title):
    archive = Archive(data)
    try:
        if "META-INF/encryption.xml" in archive.names:
            encrypted = xml(archive.read("META-INF/encryption.xml"))
            # Font obfuscation is normal EPUB packaging; encrypted text is unsupported.
            for entry in encrypted.findall(".//{*}EncryptedData"):
                method = entry.find("{*}EncryptionMethod")
                algorithm = method.get("Algorithm", "") if method is not None else ""
                if algorithm not in {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}:
                    raise BookImportError("这本 EPUB 的内容已加密，暂不支持；请使用可正常导出的未加密版本。")
        container = xml(archive.read("META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        if rootfile is None:
            raise BookImportError("EPUB 缺少书籍目录信息，请重新导出。")
        package_path = member_path("", rootfile.get("full-path", ""))
        package = xml(archive.read(package_path))
        title_node = package.find(".//{http://purl.org/dc/elements/1.1/}title")
        title = heading("".join(title_node.itertext())) if title_node is not None else fallback_title
        manifest = {item.get("id"): item for item in package.findall("{*}manifest/{*}item")}
        chunks, warnings, seen = ["# " + (title or fallback_title)], [], set()
        for ref in package.findall("{*}spine/{*}itemref"):
            if ref.get("linear", "yes") == "no":
                continue
            item = manifest.get(ref.get("idref"))
            if item is None:
                raise BookImportError("EPUB 阅读顺序指向缺失章节，请重新导出。")
            if "nav" in item.get("properties", "").split():
                continue
            if item.get("media-type") not in {"application/xhtml+xml", "text/html"}:
                warnings.append("部分非文本内容未导入。")
                continue
            name = member_path(package_path, item.get("href", ""))
            if name in seen:
                continue
            seen.add(name)
            parser = BookHTML()
            parser.feed(decode_text(archive.read(name)))
            body = parser.text()
            if not body:
                warnings.append("部分阅读条目没有可提取文字（可能是封面或图片）。")
                continue
            first_heading = next((line.lstrip("# ").strip() for line in body.splitlines() if re.match(r"^#{3,6} ", line)), "")
            chapter_title = heading(first_heading) or f"阅读单元 {len(chunks)}"
            # The spine defines chapter units; inner HTML headings remain subheadings.
            if first_heading:
                body = re.sub(r"^#{3,6} .+\n*", "", body, count=1)
            chunks.append("## " + chapter_title + "\n\n" + body)
        if len(chunks) < 2:
            raise BookImportError("EPUB 没有可提取的正文，可能是图片书或加密文件。")
        notice = "EPUB 已按书内阅读顺序转为文本；图片、音视频及复杂版式未保留。"
        return ImportedBook("\n\n".join(chunks), {"format": "epub", "units": len(chunks) - 1,
                                                       "notice": notice, "warnings": list(dict.fromkeys(warnings))})
    finally:
        archive.close()


def word_text(paragraph):
    output = []
    for item in paragraph.iter():
        if item.tag == W + "t":
            output.append(item.text or "")
        elif item.tag in {W + "tab", W + "br", W + "cr"}:
            output.append(" ")
    return "".join(output).strip()


def extract_docx(data, title):
    archive = Archive(data)
    try:
        document = xml(archive.read("word/document.xml"))
        styles = {}
        if "word/styles.xml" in archive.names:
            for style in xml(archive.read("word/styles.xml")).findall(W + "style"):
                outline = style.find(W + "pPr/" + W + "outlineLvl")
                name = style.find(W + "name")
                style_id = style.get(W + "styleId", "")
                match = re.search(r"(?:heading|标题)\s*([1-6])", (name.get(W + "val", "") if name is not None else style_id), re.I)
                if outline is not None and outline.get(W + "val", "").isdigit() and int(outline.get(W + "val")) < 6:
                    styles[style_id] = int(outline.get(W + "val")) + 1
                elif match:
                    styles[style_id] = int(match[1])
        body = document.find(W + "body")
        if body is None:
            raise BookImportError("DOCX 缺少正文，请重新另存为 .docx。")
        parts, paragraphs = ["# " + title], 0
        for block in body:
            if block.tag == W + "p":
                text = word_text(block)
                if not text:
                    continue
                paragraphs += 1
                style = block.find(W + "pPr/" + W + "pStyle")
                style_id = style.get(W + "val", "") if style is not None else ""
                outline = block.find(W + "pPr/" + W + "outlineLvl")
                level = styles.get(style_id)
                if outline is not None and outline.get(W + "val", "").isdigit() and int(outline.get(W + "val")) < 6:
                    level = int(outline.get(W + "val")) + 1
                if not level:
                    match = re.fullmatch(r"(?:Heading|标题)\s*([1-6])", style_id, re.I)
                    level = int(match[1]) if match else None
                if level:
                    parts.append("#" * min(level + 1, 6) + " " + heading(text))
                else:
                    prefix = "- " if block.find(W + "pPr/" + W + "numPr") is not None else ""
                    parts.append(prefix + text)
            elif block.tag == W + "tbl":
                rows = [[" / ".join(word_text(p) for p in cell.findall(W + "p")).replace("|", "\\|") for cell in row.findall(W + "tc")] for row in block.findall(W + "tr")]
                width = max((len(row) for row in rows), default=0)
                if width:
                    table = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
                    table.insert(1, "| " + " | ".join(["---"] * width) + " |")
                    parts.append("\n".join(table))
                    paragraphs += 1
        if not paragraphs:
            raise BookImportError("DOCX 没有可提取文字；图片中的文字需要先做 OCR。")
        if any(part.startswith("## ") for part in parts[1:]) and not parts[1].startswith("#"):
            parts.insert(1, "## 开篇")
        return ImportedBook("\n\n".join(parts), {"format": "docx", "notice": "DOCX 已转为文本，保留常见标题、段落和简单表格；图片、脚注、批注及复杂版式未保留。", "warnings": []})
    finally:
        archive.close()


def extract_pdf(data, title):
    from pypdf import PdfReader
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        raise BookImportError("PDF 已加密，暂不支持密码输入；请先在本地解密并另存。")
    if len(reader.pages) > 500:
        raise BookImportError("PDF 超过 500 页，请拆分后导入。")
    parts, blank, characters = ["# " + title], [], 0
    for number, page in enumerate(reader.pages, 1):
        contents = page.get_contents()
        if contents is not None and len(contents.get_data()) > 8 * 1024 * 1024:
            raise BookImportError("PDF 单页内容过于复杂，请拆分或导出为文本后导入。")
        text = (page.extract_text() or "").strip()
        if not text:
            blank.append(number)
            text = "（此页未提取到文字，可能为空白页或图片页；如有正文，请先做 OCR。）"
        else:
            characters += len(text)
        parts.append(f"## 第 {number} 页\n\n" + text)
        if sum(len(part) for part in parts) > MAX_TEXT:
            raise BookImportError("PDF 提取文字过多，请拆分后导入。")
    if not characters:
        raise BookImportError("PDF 没有可提取文字，可能是扫描版或图片书。请使用网页的 PDF 识别与校对入口进行 OCR。")
    warnings = [f"有 {len(blank)} 页没有提取到文字，页面中已保留提示；如为正文图片，请先做 OCR。"] if blank else []
    return ImportedBook("\n\n".join(parts), {"format": "pdf", "pages": len(reader.pages), "empty_pages": blank,
                                            "notice": "PDF 已按页提取文字，目录为原文件页码；多栏、表格和公式可能出现顺序或格式变化。", "warnings": warnings})


def convert_book(filename, content=None, content_base64=None):
    if not isinstance(filename, str) or not 0 < len(filename) <= 255:
        raise BookImportError("文件名无效。")
    filename = filename.replace("\\", "/").split("/")[-1]
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise BookImportError("支持 MD、TXT、PDF、EPUB 和 DOCX；旧版 .doc 请先另存为 .docx。")
    if content is not None and content_base64 is not None:
        raise BookImportError("请只提交一种文件内容。")
    if isinstance(content_base64, str) and len(content_base64) <= (MAX_FILE + 2) // 3 * 4:
        try:
            data = base64.b64decode(content_base64, validate=True)
        except (ValueError, TypeError):
            raise BookImportError("上传内容不完整，请重新选择文件。") from None
    elif isinstance(content, str) and suffix in {".md", ".txt"}:
        data = content.encode("utf-8")
    else:
        raise BookImportError("文件内容无效，请重新选择并上传原文件。")
    if not data or len(data) > MAX_FILE:
        raise BookImportError("文件不能为空，单本最大 25 MB。")
    title = heading(Path(filename).stem) or "未命名书籍"
    try:
        if suffix in {".md", ".txt"}:
            result = ImportedBook(decode_text(data), {"format": suffix[1:], "notice": "", "warnings": []})
        elif suffix == ".epub":
            result = extract_epub(data, title)
        elif suffix == ".docx":
            result = extract_docx(data, title)
        else:
            if not data.lstrip().startswith(b"%PDF-"):
                raise BookImportError("文件不是有效的 PDF，请确认后缀和实际格式一致。")
            # PDF parsing runs outside the web process with a wall-clock deadline.
            command = worker_command("educator.book_import", ["--pdf-worker"])
            process = subprocess.run(command,
                                     input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=45,
                                     cwd=Path(__file__).resolve().parents[1],
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if process.returncode:
                raise BookImportError("PDF 解析失败，请检查文件是否损坏，或先导出为文本。")
            value = json.loads(process.stdout.decode("utf-8"))
            if value.get("error"):
                raise BookImportError(value["error"])
            result = ImportedBook(value["text"], value["info"])
            result.text = re.sub(r"^# .+", "# " + title, result.text, count=1)
    except BookImportError:
        raise
    except subprocess.TimeoutExpired:
        raise BookImportError("PDF 解析超过 45 秒，请拆分文件或导出为文本后重试。") from None
    except Exception:
        raise BookImportError("文件无法解析，可能已损坏、加密或格式不标准，请重新导出后重试。") from None
    if not result.text.strip():
        raise BookImportError("没有找到可导入的正文文字。")
    if len(result.text.encode("utf-8")) > MAX_TEXT:
        raise BookImportError("转换后的文字超过 6 MB，请按卷或章节拆分后导入。")
    result.info["filename"] = filename
    return result


if __name__ == "__main__" and "--pdf-worker" in sys.argv:
    try:
        book = extract_pdf(sys.stdin.buffer.read(MAX_FILE + 1), "PDF 导入")
        output = {"text": book.text, "info": book.info}
    except BookImportError as exc:
        output = {"error": str(exc)}
    except Exception:
        output = {"error": "PDF 解析失败，请检查是否损坏或含不支持的内容。"}
    sys.stdout.buffer.write(json.dumps(output, ensure_ascii=False).encode("utf-8"))
