import asyncio
import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from agent_sdk import AgentEvent
from book_summarize import parse_result, summarize_book
from book_teach import load_chapters_from_progress
from pipeline_utils import check_source, rebuild_summaries, validate_offset


class OriginalTests(unittest.TestCase):
    def test_parser_accepts_documented_and_legacy_output_without_model(self):
        with patch("book_summarize.run_agent_text", side_effect=AssertionError("no model parsing")):
            for text in ["---RESULT---\nchapter_title: 前言\nnext_offset: 138\n---END---", '**章节标题**：前言\n**next_offset**：`138`', '{"chapter_title":"前言","next_offset":"138"}']:
                self.assertEqual(asyncio.run(parse_result(text)), ("前言", "138"))

    def test_nonadvancing_and_out_of_range_offsets_fail(self):
        for current, next_offset, total in [(5, "5", 10), (5, "4", 10), (5, "11", 10), (10, "END", 10)]:
            with self.assertRaises(ValueError):
                validate_offset(current, next_offset, total)

    def test_original_orchestration_persists_valid_progress_and_resumes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            book = root / "book.md"
            book.write_text("# 第一章\n内容一\n\n# 第二章\n内容二\n", encoding="utf-8")
            output = root / "summaries"
            calls = []
            async def scripted(prompt, options):
                seq = int(re.search(r"\nseq: (\d+)", prompt)[1])
                calls.append(seq)
                title = "第一章" if seq == 1 else "第二章"
                (output / f"_chunk_{seq}.md").write_text(f"## {title}\n摘要", encoding="utf-8")
                yield AgentEvent("result", text=f"---RESULT---\nchapter_title: {title}\nnext_offset: {'3' if seq == 1 else 'END'}\n---END---")
            with patch("book_summarize.run_agent", scripted), contextlib.redirect_stdout(io.StringIO()):
                asyncio.run(summarize_book(str(book), 200000, str(output)))
                self.assertEqual(calls, [1, 2])
                calls.clear()
                asyncio.run(summarize_book(str(book), 200000, str(output), start_seq=2))
            self.assertEqual(calls, [2])
            chapters = load_chapters_from_progress(str(output), str(book))
            self.assertEqual([(row[2], row[3]) for row in chapters], [(0, 3), (3, 5)])

    def test_summary_merge_refreshes_and_missing_parts_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "chapter.md"
            source.write_text("旧摘要", encoding="utf-8")
            chapters = [(1, "chapter", 0, 1, "chapter.md")]
            output = Path(rebuild_summaries(temporary, chapters))
            source.write_text("新摘要", encoding="utf-8")
            rebuild_summaries(temporary, chapters)
            self.assertEqual(output.read_text(encoding="utf-8").strip(), "新摘要")
            with self.assertRaises(ValueError):
                rebuild_summaries(temporary, [(1, "missing", 0, 1, "missing.md")])

    def test_changed_book_cannot_resume_with_old_offsets(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "book.md"
            source.write_text("原文", encoding="utf-8")
            check_source(str(source), temporary, False)
            source.write_text("新增内容\n原文", encoding="utf-8")
            with self.assertRaises(ValueError):
                check_source(str(source), temporary, True)


if __name__ == "__main__":
    unittest.main()
