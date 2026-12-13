import base64
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from educator.book_import import convert_book, BookImportError
from educator.web import Workspace


def archive_bytes(parts):
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return stream.getvalue()


def epub_bytes():
    return archive_bytes({
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
        "OPS/book.opf": '<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>导入测试：经济学</dc:title></metadata><manifest><item id="one" href="first.xhtml" media-type="application/xhtml+xml"/><item id="two" href="second.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="two"/><itemref idref="one"/></spine></package>',
        "OPS/first.xhtml": '<html><head><title>ignore title</title><script>IGNORE SCRIPT</script></head><body><h1>第一章 机会成本</h1><p>机会成本是放弃的最佳替代方案的价值。</p><nav>IGNORE NAV</nav></body></html>',
        "OPS/second.xhtml": '<html><body><h1>第二章 边际变化</h1><p>比较再增加一单位的收益与成本。</p><div hidden><div>IGNORE HIDDEN</div>IGNORE STILL HIDDEN</div></body></html>',
    })


def docx_bytes():
    return archive_bytes({
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
        "word/styles.xml": '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:style w:styleId="Chapter"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>',
        "word/document.xml": '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:pPr><w:pStyle w:val="Chapter"/></w:pPr><w:r><w:t>第一章 机会成本</w:t></w:r></w:p><w:p><w:r><w:t>放弃的最佳替代方案的价值。</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>概念</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>含义</w:t></w:r></w:p></w:tc></w:tr><w:tr><w:tc><w:p><w:r><w:t>机会成本</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>最佳替代方案</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>第二章 边际分析</w:t></w:r></w:p><w:p><w:r><w:t>比较增量收益和成本。</w:t></w:r></w:p></w:body></w:document>',
    })


def pdf_bytes(pages=("Opportunity cost", "Marginal analysis"), encrypted=False):
    """Tiny protocol fixture with a real PDF text layer, not an authored document."""
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=300, height=400)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 30 350 Td ({text}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("fixture-password")
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def convert(filename, data):
    return convert_book(filename, content_base64=base64.b64encode(data).decode("ascii"))


class BookImportTests(unittest.TestCase):
    def test_epub_uses_spine_order_and_excludes_active_hidden_and_nav_content(self):
        result = convert("book.epub", epub_bytes())
        self.assertLess(result.text.index("第二章"), result.text.index("第一章"))
        self.assertNotIn("IGNORE", result.text)
        self.assertIn("# 导入测试：经济学", result.text)
        self.assertEqual(result.info["units"], 2)

    def test_docx_preserves_headings_body_and_simple_tables(self):
        result = convert("book.docx", docx_bytes())
        self.assertIn("## 第一章 机会成本", result.text)
        self.assertIn("## 第二章 边际分析", result.text)
        self.assertIn("| 概念 | 含义 |", result.text)
        self.assertIn("| --- | --- |", result.text)
        self.assertIn("最佳替代方案", result.text)

    def test_pdf_real_text_worker_preserves_page_order_and_empty_page_notice(self):
        result = convert("book.pdf", pdf_bytes(("Opportunity cost", "", "Marginal analysis")))
        self.assertEqual(result.info["pages"], 3)
        self.assertEqual(result.info["empty_pages"], [2])
        self.assertIn("## 第 3 页", result.text)
        self.assertLess(result.text.index("Opportunity cost"), result.text.index("Marginal analysis"))
        self.assertTrue(result.info["warnings"])

    def test_scanned_or_encrypted_pdf_returns_actionable_error(self):
        with self.assertRaisesRegex(BookImportError, "OCR"):
            convert("scan.pdf", pdf_bytes(("",)))
        with self.assertRaisesRegex(BookImportError, "加密"):
            convert("locked.pdf", pdf_bytes(encrypted=True))

    def test_utf8_bom_utf16_and_gbk_text_are_readable(self):
        for encoding in ["utf-8-sig", "utf-16", "gb18030"]:
            self.assertIn("机会成本", convert("book.txt", "# 机会成本\n最佳替代方案。".encode(encoding)).text)

    def test_invalid_formats_archives_and_payloads_fail_without_import(self):
        cases = [("old.doc", b"data"), ("fake.pdf", b"not a PDF"), ("broken.epub", b"PKbroken"), ("empty.docx", archive_bytes({"wrong.xml": "<doc/>"}))]
        for filename, data in cases:
            with self.subTest(filename=filename), self.assertRaises(BookImportError):
                convert(filename, data)
        with self.assertRaises(BookImportError):
            convert_book("bad.pdf", content_base64="invalid@base64")
        with self.assertRaises(BookImportError):
            convert_book("bad.txt", content="x", content_base64="eA==")

    def test_archive_expansion_and_external_epub_resources_are_rejected(self):
        with patch("educator.book_import.MAX_EXPANDED", 100), self.assertRaisesRegex(BookImportError, "解压"):
            convert("book.epub", epub_bytes())
        with ZipFile(BytesIO(epub_bytes())) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        parts["OPS/book.opf"] = parts["OPS/book.opf"].replace(b'first.xhtml', b'https://example.invalid/first.xhtml')
        with self.assertRaisesRegex(BookImportError, "外部"):
            convert("remote.epub", archive_bytes(parts))
        parts["OPS/book.opf"] = b'<!DOCTYPE x [<!ENTITY x "bad">]><package/>'
        with self.assertRaisesRegex(BookImportError, "XML"):
            convert("entity.epub", archive_bytes(parts))

    def test_pdf_timeout_and_decoded_text_limit_have_clear_errors(self):
        with patch("educator.book_import.subprocess.run", side_effect=subprocess.TimeoutExpired("fixture", 45)), self.assertRaisesRegex(BookImportError, "45 秒"):
            convert("slow.pdf", b"%PDF-fixture")
        with patch("educator.book_import.MAX_TEXT", 10), self.assertRaisesRegex(BookImportError, "文字超过"):
            convert_book("large.txt", "这里的文字超过测试设定的长度。")

    def test_formats_reach_chapters_search_and_persisted_conversion_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(directory)
            for filename, data, expected in [("book.epub", epub_bytes(), "第二章 边际变化"), ("book.docx", docx_bytes(), "第一章 机会成本"), ("book.pdf", pdf_bytes(), "第 1 页")]:
                book = workspace.import_book(filename, content_base64=base64.b64encode(data).decode("ascii"))
                chapters = workspace.chapters(workspace.book(book["id"]))
                self.assertEqual(chapters[0]["title"], expected)
                self.assertEqual(len(chapters), 2)
                reloaded = Workspace(directory).book(book["id"])
                self.assertEqual(reloaded["import_info"]["format"], Path(filename).suffix[1:])
                chapter = workspace.chapter_content(book["id"], 1)
                self.assertTrue(chapter["evidence"])
                query = "Opportunity" if filename.endswith("pdf") else "成本" if filename.endswith("docx") else "增量"
                # For EPUB first chapter uses "增加", so use a matching source term.
                if filename.endswith("epub"):
                    query = "增加"
                self.assertTrue(workspace.retriever(reloaded).search(query))


if __name__ == "__main__":
    unittest.main()
