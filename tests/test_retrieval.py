import json
from pathlib import Path
import tempfile
import unittest

from educator.retrieval import build_index, Retriever, split_markdown


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "book.md"
        self.source.write_text("# 教材\n## 机会成本\n机会成本是放弃的最佳替代方案的价值。\n## 分工\nSpecialization means concentrating on tasks.\n", encoding="utf-8")
        self.index = self.root / "index.json"
        build_index([self.source], self.index)

    def test_chinese_and_english_search_return_actual_source_spans(self):
        retriever = Retriever(self.index)
        for query, expected in [("机会成本", "最佳替代方案"), ("specialization", "concentrating")]:
            first = retriever.search(query)[0]
            self.assertIn(expected, first["text"])
            lines = self.source.read_text(encoding="utf-8").splitlines()
            raw = "\n".join(lines[first["start_line"] - 1:first["end_line"]])
            self.assertIn(first["text"], raw)
            self.assertEqual(first["source"], str(self.source.resolve()))

    def test_unrelated_query_does_not_return_arbitrary_passages(self):
        self.assertEqual(Retriever(self.index).search("火星氩丰度"), [])

    def test_source_edit_invalidates_index(self):
        self.source.write_text("替换原文", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "重新建立索引"):
            Retriever(self.index)

    def test_long_lines_are_preserved_in_bounded_chunks(self):
        body = "甲乙丙丁" * 400
        self.source.write_text(body, encoding="utf-8")
        chunks = split_markdown(self.source, 100)
        self.assertEqual("".join(chunk.text for chunk in chunks), body)
        self.assertTrue(all(len(chunk.text) <= 100 for chunk in chunks))
        self.assertEqual(len({chunk.id for chunk in chunks}), len(chunks))

    def test_fenced_code_does_not_create_false_chapters(self):
        self.source.write_text("# 实际章节\n```python\n# 代码注释\n```\n结论\n", encoding="utf-8")
        self.assertEqual(len(split_markdown(self.source)), 1)

    def test_evidence_cannot_be_read_by_arbitrary_file_path(self):
        with self.assertRaises(ValueError):
            Retriever(self.index).get_chunk(str(self.source))

    def test_reindex_is_deterministic(self):
        before = self.index.read_text(encoding="utf-8")
        build_index([self.source], self.index)
        self.assertEqual(before, self.index.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
