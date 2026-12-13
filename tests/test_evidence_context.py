"""Verbatim context assembly invariants, not semantic answer-quality tests."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from educator.evidence_context import assemble_evidence
from educator.retrieval import Retriever, build_index
from educator.vector_search import HybridSearch
from educator.web import ChapterRetriever


class EvidenceContextTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name) / 'book.md'
        self.text = '前章禁止进入。\n' + '正文内容。\n' * 100 + '后章禁止进入。\n'
        self.source.write_text(self.text, encoding='utf-8')
        self.name = str(self.source)
        self.bounds = {self.name: (9, len(self.text) - 9)}

    def hit(self, start, end, identity='seed'):
        return {'id': identity, 'source': self.name, 'title': '章节',
                'start_char': start, 'end_char': end, 'start_line': 1,
                'end_line': 1, 'text': self.text[start:end], 'score': 1}

    def assert_exact(self, hits, budget):
        self.assertLessEqual(sum(len(h['text']) for h in hits), budget)
        self.assertEqual(len({h['id'] for h in hits}), len(hits))
        for hit in hits:
            a, b = hit['start_char'], hit['end_char']
            self.assertEqual(self.text[a:b], hit['text'])
            self.assertGreaterEqual(a, self.bounds[self.name][0])
            self.assertLessEqual(b, self.bounds[self.name][1])
            self.assertEqual(hit['start_line'], self.text.count('\n', 0, a) + 1)
            self.assertEqual(hit['end_line'], self.text.count('\n', 0, b - 1) + 1)
        ordered = sorted(hits, key=lambda h: h['start_char'])
        self.assertTrue(all(a['end_char'] <= b['start_char'] for a, b in zip(ordered, ordered[1:])))

    def test_overlaps_merge_and_allow_later_independent_evidence(self):
        hits, stats = assemble_evidence([self.hit(20, 110, 'a'), self.hit(80, 140, 'b'),
                                        self.hit(350, 410, 'c')], self.bounds, 2, 300, 0)
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]['seed_ids'], ['a', 'b'])
        self.assertEqual(stats['merged_candidates'], 1)
        self.assertEqual(stats['context_chars'], 180)
        self.assert_exact(hits, 300)

    def test_all_ranked_seeds_reserved_before_neighbors(self):
        hits, stats = assemble_evidence([self.hit(20, 120, 'a'), self.hit(350, 450, 'b')], self.bounds, 2, 220)
        self.assertEqual(len(hits), 2)
        self.assertTrue(all(h['seed_ids'] in (['a'], ['b']) for h in hits))
        self.assertLessEqual(stats['neighbor_chars'], 20)
        self.assert_exact(hits, 220)

    def test_boundary_and_budget_hold_for_many_window_sizes(self):
        for budget in (1, 7, 50, 100, 400, 8000):
            hits, _ = assemble_evidence([self.hit(10, 300), self.hit(200, 500, 'b')], self.bounds, 4, budget)
            self.assertTrue(hits)
            self.assert_exact(hits, budget)

    def test_outside_and_invalid_spans_cannot_be_reintroduced(self):
        hits, _ = assemble_evidence([self.hit(0, 20), self.hit(500, 999), self.hit(100, 90)], self.bounds)
        self.assertEqual(hits, [])

    def test_zero_and_noninteger_budgets_rejected(self):
        for budget in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                assemble_evidence([], self.bounds, budget=budget)

    def test_web_can_cross_pdf_page_heading_but_not_reading_unit(self):
        text = '# 前章\n禁止进入。\n## 当前章\n专业化提高效率。\n## 第 2 页\n相邻页的补充解释。\n## 后章\n外部原文。\n'
        self.source.write_text(text, encoding='utf-8')
        chapters = [{'id': 1, 'start_line': 3, 'end_line': 6}]
        index = Path(self.temp.name) / 'index.json'
        build_index([self.source], index, 1800, 'structure', 200, chapters)
        base = Retriever(index)
        engine = HybridSearch(base)
        wrapped = ChapterRetriever(base, chapters[0], engine, 'bm25')
        hits = wrapped.search('专业化提高效率')
        self.assertTrue(hits)
        self.assertIn('相邻页的补充解释', hits[0]['text'])
        self.assertNotIn('禁止进入', hits[0]['text'])
        self.assertNotIn('外部原文', hits[0]['text'])
        self.assertEqual(wrapped.diagnostics['context_assembly'], 'chapter_v1')
        self.assertTrue(all(text[h['start_char']:h['end_char']] == h['text'] for h in hits))
        original = engine.search('专业化提高效率', mode='bm25')
        self.assertNotIn('相邻页的补充解释', original[0]['text'])

    def test_different_sources_are_never_merged(self):
        other = Path(self.temp.name) / 'other.md'
        other.write_text(self.text, encoding='utf-8')
        second = {**self.hit(20, 120, 'b'), 'source': str(other)}
        hits, _ = assemble_evidence([self.hit(20, 120, 'a'), second],
                                  {**self.bounds, str(other): self.bounds[self.name]}, margin=0)
        self.assertEqual(len(hits), 2)
        self.assertNotEqual(hits[0]['id'], hits[1]['id'])

    def test_pdf_formula_control_characters_do_not_shift_chapter_boundaries(self):
        text = '# 第一章\n公式\f绝对值\f继续\n## 第二章\n秘密在第二章。\n'
        self.source.write_text(text, encoding='utf-8')
        lines = text.splitlines(keepends=True)
        second = next(i for i, line in enumerate(lines, 1) if '第二章' in line)
        chapters = [{'id': 1, 'start_line': 1, 'end_line': second - 1},
                    {'id': 2, 'start_line': second, 'end_line': len(lines)}]
        index = Path(self.temp.name) / 'index.json'
        build_index([self.source], index, 1800, 'structure', 200, chapters)
        base = Retriever(index)
        boundary = text.index('## 第二章')
        first = [c for c in base.chunks if c.chapter_id == 1]
        self.assertTrue(all(c.end_char <= boundary for c in first))
        hits = ChapterRetriever(base, chapters[0], HybridSearch(base), 'bm25').search('公式')
        self.assertTrue(hits)
        self.assertNotIn('秘密', hits[0]['text'])
        self.assertLess(hits[0]['end_line'], second)

    def test_web_fallback_is_explicit_and_bounded_even_with_large_chunks(self):
        self.source.write_text('# 章节\n' + '原文段落内容。\n' * 2000, encoding='utf-8')
        chapter = {'id': 1, 'start_line': 1, 'end_line': 2001}
        index = Path(self.temp.name) / 'index.json'
        build_index([self.source], index, 8000, 'structure', 200, [chapter])
        base = Retriever(index)
        wrapped = ChapterRetriever(base, chapter, HybridSearch(base), 'bm25')
        hits = wrapped.search('zzzz-no-matching-terms')
        self.assertTrue(wrapped.diagnostics['context_fallback'])
        self.assertLessEqual(sum(len(h['text']) for h in hits), 8000)
        self.assertEqual(wrapped.diagnostics['context_chars'], sum(len(h['text']) for h in hits))
        self.assertTrue(all(h['retrieval_method'] == 'chapter_context' for h in hits))
        with patch.dict(os.environ, {'EDUCATOR_CONTEXT_ASSEMBLY': 'legacy'}):
            old = wrapped.search('原文段落')
        self.assertTrue(all('context_assembly' not in h for h in old))


if __name__ == '__main__':
    unittest.main()
