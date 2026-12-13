"""Transport/control fixtures; these tests do not measure semantic model quality."""
from contextlib import closing
from array import array
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from educator.retrieval import Retriever, build_index
from educator.vector_search import EmbeddingClient, VectorCache, HybridSearch, Reranker, RetrievalServiceError
from educator.web import ChapterRetriever


class VectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.requests = []
        self.invalid, self.status = False, 200
        self.base64 = False
        test = self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                test.requests.append(data)
                self.send_response(test.status)
                self.end_headers()
                if self.path.endswith('/embeddings'):
                    rows = [{'index': i, 'embedding': [1, 0] if ('效率' in text or 'specialization' in text.lower()) else [0, 1]} for i, text in enumerate(data['input'])]
                    if test.invalid:
                        rows[0]['embedding'] = [float('nan'), 0]
                    if test.base64:
                        for row in rows:
                            row['embedding'] = base64.b64encode(array('f',row['embedding']).tobytes()).decode()
                    response = {'data': list(reversed(rows)), 'usage': {'total_tokens': len(rows) * 10}}
                else:
                    response = {'output': {'results': [{'index': i, 'relevance_score': i / 10} for i in reversed(range(len(data['input']['documents'])))]}, 'usage': {'total_tokens': 20}}
                self.wfile.write(json.dumps(response).encode())
            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        env = patch.dict(os.environ, {'EDUCATOR_EMBEDDING_API_KEY':'fixture-key', 'EDUCATOR_EMBEDDING_BASE_URL':f'http://127.0.0.1:{self.server.server_port}/v1',
                                     'EDUCATOR_EMBEDDING_DIMENSIONS':'2', 'EDUCATOR_EMBEDDING_MODEL':'fixture-embedding',
                                     'EDUCATOR_RERANK_API_KEY':'fixture-key','EDUCATOR_RERANK_URL':f'http://127.0.0.1:{self.server.server_port}/rerank'})
        env.start()
        self.addCleanup(env.stop)
        self.cache = VectorCache(self.root / 'vectors.sqlite', EmbeddingClient())

    def book(self, text):
        source = self.root / 'book.md'
        source.write_text(text, encoding='utf-8')
        index = self.root / 'index.json'
        build_index([source], index, 150, 'structure', 20)
        return Retriever(index)

    def test_batch_order_usage_and_persistent_content_cache(self):
        texts = [f'文档{i}' for i in range(23)] + ['效率']
        report = self.cache.ensure(texts + texts[:2])
        self.assertEqual(report['api_calls'], 3)
        self.assertEqual(report['usage']['total_tokens'], 240)
        self.assertEqual(list(self.cache.get('效率')), [1, 0])
        again = VectorCache(self.cache.path, EmbeddingClient()).ensure(texts)
        self.assertEqual(again['api_calls'], 0)
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(all(len(request['input']) <= 10 for request in self.requests))

    def test_model_change_does_not_reuse_other_vector_space(self):
        self.cache.ensure(['原文'])
        with patch.dict(os.environ, {'EDUCATOR_EMBEDDING_MODEL':'another-model'}):
            other = VectorCache(self.cache.path, EmbeddingClient())
        self.assertIsNone(other.get('原文'))

    def test_compact_base64_response_is_decoded_and_validated(self):
        self.base64 = True
        self.cache.ensure(['效率'])
        self.assertEqual(self.requests[0]['encoding_format'], 'base64')
        self.assertEqual(list(self.cache.get('效率')), [1,0])

    def test_transient_retry_is_bounded_and_auth_errors_are_not_retried(self):
        with patch('educator.vector_search.post_json',side_effect=RetrievalServiceError('temporary',retryable=True)) as request, patch('educator.vector_search.time.sleep'):
            with self.assertRaises(RetrievalServiceError):
                self.cache.client.embed(['效率'])
            self.assertEqual(request.call_count,2)
        with patch('educator.vector_search.post_json',side_effect=RetrievalServiceError('HTTP 401')) as request:
            with self.assertRaises(RetrievalServiceError):
                self.cache.client.embed(['效率'])
            self.assertEqual(request.call_count,1)

    def test_invalid_vectors_and_http_errors_are_safe_and_not_cached(self):
        self.invalid = True
        with self.assertRaises(RetrievalServiceError):
            self.cache.ensure(['原文'])
        self.assertIsNone(self.cache.get('原文'))
        self.status = 401
        with self.assertRaises(RetrievalServiceError) as caught:
            self.cache.ensure(['原文'])
        self.assertNotIn('fixture-key', str(caught.exception))

    def test_missing_book_vectors_fall_back_without_generating_them_in_question(self):
        base = self.book('# 专业化\nSpecialization improves production.\n')
        engine = HybridSearch(base, self.cache)
        engine.search('效率')
        self.assertEqual(self.requests, [])
        self.assertEqual(engine.diagnostics['actual'], 'bm25')
        self.assertTrue(engine.diagnostics['warnings'])

    def test_cross_language_fixture_hybrid_scope_and_reranker_protocol(self):
        base = self.book('# Specialization\nSpecialization improves output.\n# Markets\nMarkets limit specialization.\n')
        self.cache.ensure([self.cache.text(chunk) for chunk in base.chunks])
        allowed = {base.chunks[0].id}
        engine = HybridSearch(base, self.cache, Reranker())
        hits = engine.search('效率', 2, allowed, 'hybrid_rerank')
        self.assertEqual([hit['id'] for hit in hits], list(allowed))
        self.assertEqual(engine.diagnostics['actual'], 'hybrid_rerank')
        self.assertIn('rerank_score', hits[0])
        self.assertEqual(len(self.requests[-1]['input']['documents']), 1)

    def test_chapter_is_filtered_before_bm25_candidate_limit(self):
        base = self.book(''.join(f'# Outside {i}\ndivision division division\n' for i in range(20)) + '# Selected\ndivision and exchange.\n')
        target = base.chunks[-1]
        chapter = {'id': 99, 'start_line': target.start_line, 'end_line': target.end_line}
        hits = ChapterRetriever(base, chapter).search('division')
        self.assertEqual(hits[0]['id'], target.id)
        self.assertEqual(hits[0]['retrieval_method'], 'chapter_bm25')

    def test_context_budget_and_expansion_are_source_exact(self):
        base = self.book('# 专业化\n' + '效率。\n' * 100 + '# 其他\n外部内容\n')
        engine = HybridSearch(base)
        hits = engine.search('效率', 4, mode='bm25', max_context_chars=500)
        self.assertLessEqual(sum(len(hit['text']) for hit in hits), 500)
        text = Path(base.chunks[0].source).read_text(encoding='utf-8')
        for hit in hits:
            self.assertEqual(text[hit['start_char']:hit['end_char']], hit['text'])
            self.assertNotIn('外部内容', hit['text'])

    def test_cancellation_preserves_completed_cache(self):
        self.cache.ensure(['已完成'])
        with self.assertRaises(RetrievalServiceError):
            self.cache.ensure(['已完成','未完成'], cancel=lambda:True)
        self.assertIsNotNone(self.cache.get('已完成'))
        self.assertIsNone(self.cache.get('未完成'))

    def test_one_failed_batch_does_not_discard_successful_inflight_batches(self):
        def embed(texts):
            if texts[0] == '0':
                raise RetrievalServiceError('fixture failed batch')
            return [[1.,0.] for text in texts], {'total_tokens': len(texts)}
        with patch.object(self.cache.client,'embed',side_effect=embed):
            with self.assertRaises(RetrievalServiceError):
                self.cache.ensure([str(i) for i in range(20)])
        self.assertIsNone(self.cache.get('0'))
        self.assertIsNotNone(self.cache.get('19'))


if __name__ == '__main__':
    unittest.main()
