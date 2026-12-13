"""Original PDF transport, local page rendering, and zero-model reading paths."""
import base64
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from educator.book_import import ImportedBook
from educator.web import Workspace
from tests.http_fixture import running_api
from tests.test_book_import import pdf_bytes


class PDFReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Workspace(Path(self.temp.name))
        self.base = self.enterContext(running_api(self.workspace))
        self.data = pdf_bytes()

    def import_pdf(self):
        return self.workspace.import_book('book.pdf', content_base64=base64.b64encode(self.data).decode())

    def test_reading_chapters_directories_and_original_files_never_call_models(self):
        with patch('educator.models.ModelClient.complete', side_effect=AssertionError('no model during reading')), \
             patch('educator.vector_search.EmbeddingClient.embed', side_effect=AssertionError('no embedding during reading')):
            book = self.import_pdf()
            with urlopen(f'{self.base}/api/books/{book["id"]}/chapters') as response:
                chapters = json.load(response)
            with urlopen(f'{self.base}/api/books/{book["id"]}/chapters/{chapters[0]["id"]}') as response:
                result = json.load(response)
            self.assertTrue(result['pdf_source']['available'])
            with urlopen(self.base + result['pdf_source']['url']) as response:
                self.assertEqual(response.read(), self.data)
                self.assertEqual(response.headers['Content-Type'], 'application/pdf')
                self.assertEqual(response.headers['Accept-Ranges'], 'bytes')

    def test_original_pdf_range_requests_are_exact_and_invalid_ranges_fail(self):
        book = self.import_pdf()
        url = f'{self.base}/api/books/{book["id"]}/original.pdf'
        for value, expected in [('bytes=0-15', self.data[:16]), ('bytes=-12', self.data[-12:]),
                                ('bytes=20-', self.data[20:])]:
            with self.subTest(value=value), urlopen(Request(url, headers={'Range': value})) as response:
                self.assertEqual(response.status, 206)
                self.assertEqual(response.read(), expected)
                self.assertEqual(int(response.headers['Content-Length']), len(expected))
                self.assertTrue(response.headers['Content-Range'].startswith('bytes '))
        for value in ['bytes=-0', 'bytes=10-2', 'bytes=0-1,5-9', 'bytes=-', f'bytes={len(self.data)}-']:
            with self.subTest(value=value), self.assertRaises(HTTPError) as caught:
                urlopen(Request(url, headers={'Range': value}))
            self.assertEqual(caught.exception.code, 416)
            caught.exception.close()

    def test_pdf_source_missing_is_explicit_instead_of_returning_transcript(self):
        book = self.workspace.save_converted_book('old.pdf', ImportedBook('# Old\n## 第 1 页\n旧提取文字', {'format': 'pdf', 'pages': 1}))
        self.assertFalse(self.workspace.chapter_content(book['id'], 1)['pdf_source']['available'])
        with self.assertRaises(HTTPError) as caught:
            urlopen(f'{self.base}/api/books/{book["id"]}/original.pdf')
        self.assertEqual(caught.exception.code, 404)
        self.assertNotIn(b'%PDF', caught.exception.read())
        caught.exception.close()

    @unittest.skipUnless(importlib.util.find_spec('pypdfium2'), 'local PDF renderer not installed')
    def test_legacy_uploads_keep_original_pdf_and_render_only_requested_page(self):
        book = self.import_pdf()
        original = self.workspace.original_pdf_path(self.workspace.book(book['id']))
        self.assertEqual(original.read_bytes(), self.data)
        with urlopen(f'{self.base}/api/books/{book["id"]}/pages/1.png', timeout=45) as response:
            self.assertTrue(response.read().startswith(b'\x89PNG\r\n\x1a\n'))
        cache = self.workspace.root / 'pdf-previews' / book['id']
        self.assertEqual([p.name for p in cache.glob('*.png')], ['page-1.png'])
        before = (cache / 'page-1.png').stat().st_mtime_ns
        self.workspace.pdf_page_image(self.workspace.book(book['id']), 1)
        self.assertEqual(before, (cache / 'page-1.png').stat().st_mtime_ns)
        for page in (0, 3, True):
            with self.assertRaises(ValueError):
                self.workspace.pdf_page_image(self.workspace.book(book['id']), page)


if __name__ == '__main__':
    unittest.main()
