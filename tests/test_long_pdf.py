"""Long-PDF upload, resumability and chapter boundaries; no quality-score claims."""
import base64
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from educator.book_import import BookImportError
from educator.ocr_import import recognize_document, read_json, write_json
from educator.pdf_structure import MAX_PDF_FILE, UPLOAD_CHUNK, extract_outline, outline_units, validate_units, reading_units
from educator.web import Workspace
from tests.test_book_import import pdf_bytes


class LongPDFTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Workspace(self.temp.name)
        self.jobs = self.workspace.import_jobs

    def upload(self, data=None):
        data = data or pdf_bytes()
        return self.jobs.create_upload({'filename': 'long.pdf', 'size': len(data), 'fingerprint': 'b' * 64}), data

    def test_chunk_replays_and_restart_resume_use_actual_saved_length(self):
        job, data = self.upload()
        first = data[:100]
        payload = {'offset': 0, 'content_base64': base64.b64encode(first).decode()}
        self.jobs.upload_chunk(job['id'], payload)
        self.jobs.upload_chunk(job['id'], payload)
        reloaded = Workspace(self.workspace.root).import_jobs
        self.assertEqual(reloaded.get(job['id'])['status'], 'uploading')
        self.assertEqual(reloaded.get(job['id'])['uploaded_bytes'], 100)
        reloaded.upload_chunk(job['id'], {'offset': 100, 'content_base64': base64.b64encode(data[100:]).decode()})
        with patch.object(reloaded, '_launch'):
            finished = reloaded.finish_upload(job['id'])
            self.assertEqual(reloaded.finish_upload(job['id'])['id'], job['id'])
        self.assertEqual(finished['source_sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual((reloaded.folder(job['id']) / 'source.pdf').read_bytes(), data)

    def test_chunk_rejects_gaps_conflicting_replays_oversize_and_incomplete_finish(self):
        job, data = self.upload()
        with self.assertRaises(BookImportError):
            self.jobs.finish_upload(job['id'])
        for payload in [{'offset': 1, 'content_base64': base64.b64encode(data[:20]).decode()},
                        {'offset': 0, 'content_base64': '*bad*'},
                        {'offset': False, 'content_base64': 'YQ=='}]:
            with self.subTest(payload=payload), self.assertRaises(BookImportError):
                self.jobs.upload_chunk(job['id'], payload)
        self.jobs.upload_chunk(job['id'], {'offset': 0, 'content_base64': base64.b64encode(data[:20]).decode()})
        with self.assertRaises(BookImportError):
            self.jobs.upload_chunk(job['id'], {'offset': 0, 'content_base64': base64.b64encode(b'x' * 20).decode()})
        self.assertEqual(UPLOAD_CHUNK, 2 * 1024 * 1024)

    def test_long_upload_limit_is_separate_from_legacy_import_limit(self):
        job = self.jobs.create_upload({'filename': 'long.pdf', 'size': 32_077_622, 'fingerprint': 'a' * 64})
        self.assertEqual(job['status'], 'uploading')
        self.assertEqual((self.jobs.folder(job['id']) / 'upload.part').stat().st_size, 0)
        with self.assertRaises(BookImportError):
            self.jobs.create_upload({'filename': 'huge.pdf', 'size': MAX_PDF_FILE + 1, 'fingerprint': 'a' * 64})

    def test_outline_levels_deduplicate_pages_and_keep_opening_pages(self):
        rows = [{'title': '第一章', 'page': 3, 'level': 1}, {'title': '第一节', 'page': 3, 'level': 2},
                {'title': '第二节', 'page': 5, 'level': 2}, {'title': '第二章', 'page': 7, 'level': 1}]
        self.assertEqual([row['page'] for row in outline_units(rows, 2, 9)], [1, 3, 5, 7])
        self.assertEqual([row['page'] for row in outline_units(rows, 1, 9)], [1, 3, 7])
        for invalid in [[{'page': 2, 'title': '遗漏前文'}], [{'page': 1, 'title': 'a'}, {'page': 1, 'title': 'b'}],
                        [{'page': 1, 'title': 'a'}, {'page': 11, 'title': 'b'}]]:
            with self.assertRaises(BookImportError):
                validate_units(invalid, 9)

    def test_page_shared_by_two_chapters_keeps_prior_exercise_out_of_new_chapter(self):
        lines = ['## 第 1 页', '第一章内容', '## 第 2 页', '上一章练习', '4.6 暂退法（Dropout）', 'Dropout 正文', '## 第 3 页', 'Dropout 小结', '4.7 前向传播', '下一章正文']
        ranges = [{'start_line': 1, 'end_line': 2}, {'start_line': 3, 'end_line': 6}, {'start_line': 7, 'end_line': 10}]
        units = reading_units([{'page': 1, 'title': '第一章'}, {'page': 2, 'title': '暂退法（Dropout）'},
                               {'page': 3, 'title': '前向传播'}], ranges, lines)
        self.assertEqual((units[1]['start_line'], units[1]['end_line']), (5, 8))
        self.assertEqual(units[0]['pdf_end_page'], 2)
        self.assertEqual(units[1]['pdf_end_page'], 3)

    def test_outline_confirmation_maps_multiple_pages_to_one_chapter_and_preserves_page_images(self):
        from tests.test_ocr_import import OCRJobTests
        fixture = OCRJobTests()
        fixture.jobs = self.jobs
        fixture.workspace = self.workspace
        job = fixture.make_review()
        result = self.jobs.action(job['id'], 'confirm', {'title': '修改后的书名', 'pages': ['第一页', '第二页'],
                'reading_units': [{'page': 1, 'title': '整章'}]})
        book = result['book']
        chapters = self.workspace.chapters(self.workspace.book(book['id']))
        self.assertEqual(len(chapters), 1)
        self.assertEqual((chapters[0]['pdf_start_page'], chapters[0]['pdf_end_page']), (1, 2))
        original = self.workspace.chapter_content(book['id'], 1)['original']
        self.assertIn('第一页', original)
        self.assertIn('第二页', original)
        self.assertEqual(book['title'], '修改后的书名')

    @unittest.skipUnless(importlib.util.find_spec('pypdfium2'), 'Optional local PDF preview dependency')
    def test_interrupted_text_extraction_reuses_completed_pages_and_previews_are_lazy(self):
        from pypdf._page import PageObject
        job, data = self.upload()
        self.jobs.upload_chunk(job['id'], {'offset': 0, 'content_base64': base64.b64encode(data).decode()})
        with patch.object(self.jobs, '_launch'):
            self.jobs.finish_upload(job['id'])
        folder = self.jobs.folder(job['id'])
        original, calls = PageObject.extract_text, []

        def interrupted(page):
            calls.append(page)
            if len(calls) == 2:
                raise BookImportError('Simulated interruption')
            return original(page)

        with patch.object(PageObject, 'extract_text', interrupted), self.assertRaises(BookImportError):
            recognize_document(folder)
        self.assertTrue((folder / 'page-text/1.json').is_file())
        self.assertFalse((folder / 'page-1.png').exists())
        calls.clear()

        def counted(page):
            calls.append(page)
            return original(page)

        with patch.object(PageObject, 'extract_text', counted):
            recovered = recognize_document(folder)
        self.assertEqual(len(calls), 1)
        self.assertEqual(recovered['reused_pages'], 1)
        self.assertEqual(len(recovered['pages']), 2)
        self.assertFalse((folder / 'page-2.png').exists())
        self.assertTrue(self.jobs.page_image(job['id'], 2).read_bytes().startswith(b'\x89PNG'))

    def test_ordinary_retry_keeps_page_generation_but_full_ocr_replaces_it(self):
        from tests.test_ocr_import import OCRJobTests
        fixture = OCRJobTests();fixture.jobs = self.jobs;fixture.workspace = self.workspace
        job = fixture.make_review()
        with patch.object(self.jobs, '_launch'):
            resumed = self.jobs.action(job['id'], 'retry', {})
        self.assertEqual(resumed['generation'], job['generation'])

    def test_progress_write_retries_temporary_windows_file_contention(self):
        from pipeline_utils import atomic_text
        path = Path(self.temp.name) / 'progress.json'
        with patch('educator.ocr_import.atomic_text', side_effect=[PermissionError('temporarily open'), None]) as writer, \
                patch('educator.ocr_import.time.sleep'):
            write_json(path, {'done': 10})
        self.assertEqual(writer.call_count, 2)
        self.assertEqual(writer.call_args.args[1], '{"done": 10}')
