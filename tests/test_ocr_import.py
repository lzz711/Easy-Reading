"""Job-controller fixtures; these do not evaluate OCR model accuracy."""
import base64
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from educator.book_import import BookImportError
from educator.ocr_import import write_json
from educator.web import Workspace
from tests.test_book_import import pdf_bytes


class HeldProcess:
    def __init__(self):
        self.returncode = None
        self.killed = False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -1

    def wait(self, timeout=None):
        return self.returncode


class OCRJobTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Workspace(self.temporary.name)
        self.jobs = self.workspace.import_jobs

    def create_held(self):
        payload = {"filename": "scan.pdf", "content_base64": base64.b64encode(pdf_bytes()).decode("ascii")}
        with patch.object(self.jobs, "_launch"):
            return self.jobs.create(payload)

    def make_review(self):
        job = self.create_held()
        folder = self.jobs.folder(job["id"])
        job.update(status="review", message="控制流测试夹具")
        write_json(folder / "job.json", job)
        write_json(folder / "result.json", {"pages": [
            {"number": 1, "text": "识别错字：机绘成本", "method": "ocr", "low_confidence_lines": 1, "lines": 1},
            {"number": 2, "text": "原有文字层", "method": "text", "low_confidence_lines": 0, "lines": 0}],
            "warnings": [], "ocr_engine": "controller-fixture-NOT-OCR"})
        (folder / "page-1.png").write_bytes(b"fixture-image-bytes")
        return job

    def test_confirm_is_required_before_book_is_created_and_edits_are_indexed(self):
        job = self.make_review()
        self.assertEqual(len(self.workspace.books()), 2)
        book = self.jobs.action(job["id"], "confirm", {"pages": ["机会成本是最佳替代方案的价值。", "第二页正文"],
                                                        "generation_mode": "on_open"})["book"]
        self.assertEqual(len(self.workspace.books()), 3)
        self.assertEqual(book["import_info"]["edited_pages"], [1, 2])
        self.assertEqual(book["import_info"]["ocr_pages"], [1])
        self.assertEqual(book["import_info"]["generation_mode"], "on_open")
        content = self.workspace.chapter_content(book["id"], 1)
        self.assertIn("机会成本", content["original"])
        self.assertTrue(self.workspace.retriever(self.workspace.book(book["id"])).search("最佳替代"))
        replay = self.jobs.action(job["id"], "confirm", {"pages": []})
        self.assertEqual(replay["book"]["id"], book["id"])
        self.assertEqual(len(self.workspace.books()), 3)

    def test_page_mapping_survives_markdown_like_ocr_text(self):
        job = self.make_review()
        book = self.jobs.action(job["id"], "confirm", {"pages": ["## 识别出的章节标题\n```\n文字", "末页内容"]})["book"]
        chapters = self.workspace.chapters(self.workspace.book(book["id"]))
        self.assertEqual([chapter["title"] for chapter in chapters], ["第 1 页", "第 2 页"])
        self.assertIn("末页内容", self.workspace.chapter_content(book["id"], 2)["original"])
        self.assertNotIn("末页内容", self.workspace.chapter_content(book["id"], 1)["original"])

    def test_cancel_terminates_worker_and_never_adds_a_book(self):
        job = self.create_held()
        process = HeldProcess()
        with patch("educator.ocr_import.subprocess.Popen", return_value=process):
            with self.jobs.lock:
                self.jobs._launch(job["id"])
            self.jobs.action(job["id"], "cancel", {})
            deadline = time.monotonic() + 5
            while self.jobs.get(job["id"])["status"] == "processing" and time.monotonic() < deadline:
                time.sleep(.02)
        self.assertEqual(self.jobs.get(job["id"])["status"], "cancelled")
        self.assertTrue(process.killed)
        self.assertEqual(len(self.workspace.books()), 2)

    def test_restart_recovers_interrupted_job_and_retry_preserves_source(self):
        job = self.create_held()
        folder = self.jobs.folder(job["id"])
        original = (folder / "source.pdf").read_bytes()
        restarted = Workspace(self.workspace.root).import_jobs
        self.assertEqual(restarted.get(job["id"])["status"], "failed")
        with patch.object(restarted, "_launch"):
            retry = restarted.action(job["id"], "retry", {"force_ocr": True})
        self.assertEqual(retry["status"], "processing")
        self.assertTrue(retry["force_ocr"])
        self.assertNotEqual(retry["generation"], job["generation"])
        self.assertEqual((folder / "source.pdf").read_bytes(), original)

    def test_wrong_state_bad_ids_empty_and_incomplete_edits_are_rejected(self):
        job = self.create_held()
        with self.assertRaises(BookImportError):
            self.jobs.action(job["id"], "confirm", {"pages": ["too early"]})
        for identity in ["../books", "x" * 32]:
            with self.assertRaises(BookImportError):
                self.jobs.get(identity)
        job = self.make_review()
        for pages in [[""], ["", ""], [None, "x"]]:
            with self.assertRaises(BookImportError):
                self.jobs.action(job["id"], "confirm", {"pages": pages})
        self.assertEqual(len(self.workspace.books()), 2)


if __name__ == "__main__":
    unittest.main()
