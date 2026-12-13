import json
from pathlib import Path
import tempfile
import unittest

from educator.chunking import chunk_source, STRATEGIES
from educator.retrieval_benchmark import benchmark, span_coverage


class ChunkingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.book = self.root / 'book.md'
        self.book.write_text('# Book\n## One\n' + 'A complete sentence. ' * 45 + '\n\n## Two\n' + '第二章的一段文字。' * 45, encoding='utf-8')

    def test_three_strategies_are_deterministic_bounded_and_source_addressable(self):
        text = self.book.read_text(encoding='utf-8')
        for strategy in STRATEGIES:
            chunks = chunk_source(self.book, 180, 20, strategy)
            self.assertEqual(chunks, chunk_source(self.book, 180, 20, strategy))
            covered = set()
            for chunk in chunks:
                self.assertLessEqual(len(chunk['text']), 180)
                self.assertEqual(chunk['text'], text[chunk['start_char']:chunk['end_char']])
                covered.update(range(chunk['start_char'], chunk['end_char']))
            self.assertTrue(all(i in covered for i, c in enumerate(text) if not c.isspace()))

    def test_external_chapter_boundaries_hold_for_all_strategies(self):
        text = self.book.read_text(encoding='utf-8')
        chapters = [{'id':1,'start_line':1,'end_line':5},{'id':2,'start_line':6,'end_line':6}]
        boundary = text.index('第二章')
        for strategy in STRATEGIES:
            for chunk in chunk_source(self.book, 180, 20, strategy, chapters):
                self.assertFalse(chunk['start_char'] < boundary < chunk['end_char'])
                self.assertEqual(chunk['chapter_id'], 1 if chunk['start_char'] < boundary else 2)

    def test_code_headings_do_not_split_sections(self):
        self.book.write_text('# Actual\n```python\n# comment\n```\nConclusion\n', encoding='utf-8')
        chunks = chunk_source(self.book, 180, 20)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]['title'], 'Actual')

    def test_chinese_sentence_boundaries_need_no_space_after_punctuation(self):
        self.book.write_text('这是一个完整的中文句子。'*30, encoding='utf-8')
        chunks = chunk_source(self.book, 101, 10, 'recursive')
        self.assertTrue(all(chunk['text'].endswith('。') for chunk in chunks))

    def test_union_coverage_counts_cross_chunk_evidence_and_ignores_overlap(self):
        self.assertEqual(span_coverage([[10,30]], [(5,20),(15,35)]), 1)
        self.assertEqual(span_coverage([[10,30]], [(10,15),(10,15)]), .25)

    def test_comparison_uses_one_source_annotation_for_three_chunkings(self):
        self.book.write_text('# Example\n' + 'x'*110 + 'unique evidence sentence' + 'x'*110, encoding='utf-8')
        data = self.root/'cases.jsonl'
        data.write_text(json.dumps({'id':'one','question':'unique evidence sentence','evidence_text':['unique evidence sentence']}), encoding='utf-8')
        report = benchmark(self.book, data, self.root/'report', max_chars=130, overlap=10)
        self.assertEqual(len(report['rows']), 3)
        self.assertTrue(all(row['valid_for_requested_mode'] for row in report['rows']))
        self.assertTrue((self.root/'report/report.md').is_file())


if __name__ == '__main__':
    unittest.main()
