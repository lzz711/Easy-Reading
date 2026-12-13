"""Real service smoke test over a prepared chapter; no answer generation."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from educator.web import Workspace
from educator.vector_search import HybridSearch, Reranker
from educator.retrieval_benchmark import annotations, span_coverage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--book', default='wealth')
    parser.add_argument('--chapter', type=int, default=2)
    parser.add_argument('--dataset', default='evals/wealth-chapter-dev.jsonl')
    parser.add_argument('--output', default='artifacts/wealth-chapter-retrieval/report.json')
    args = parser.parse_args()
    workspace = Workspace()
    book = workspace.book(args.book)
    chapter = workspace.chapter(book, args.chapter)
    base, cache = workspace.retriever(book), workspace.vector_cache()
    cases = annotations(book['source'], args.dataset)
    allowed = {chunk.id for chunk in base.chunks if chunk.chapter_id == args.chapter}
    if not allowed or any(cache.get(cache.text(chunk)) is None for chunk in base.chunks if chunk.id in allowed):
        raise ValueError('请先在网页准备本章所在书籍的语义索引；脚本不自动向量化整本书。')
    preparation = cache.ensure([case['question'] for case in cases])
    source = Path(book['source']).read_text(encoding='utf-8-sig')
    rows = []
    for mode in ('bm25', 'hybrid', 'hybrid_rerank'):
        engine = HybridSearch(base, cache, Reranker() if mode == 'hybrid_rerank' else None)
        results = []
        for case in cases:
            hits = engine.search(case['question'], 4, allowed, mode, False, 8000)
            if any(source[hit['start_char']:hit['end_char']] != hit['text'] for hit in hits):
                raise ValueError('返回片段无法对齐原书，停止生成报告。')
            spans = [(hit['start_char'], hit['end_char']) for hit in hits]
            coverage = statistics.mean(span_coverage([gold], spans) for gold in case['gold_spans']) if case['gold_spans'] else None
            results.append({'id': case['id'], 'question': case['question'], 'gold_spans': case['gold_spans'],
                            'evidence_character_coverage': coverage, 'retrieved_spans': spans, 'retrieval': engine.diagnostics})
        rows.append({'requested_mode': mode, 'valid': all(row['retrieval']['actual'] == mode for row in results),
                     'mean_positive_coverage': statistics.mean(row['evidence_character_coverage'] for row in results if row['evidence_character_coverage'] is not None),
                     'rows': results})
    report = {'evaluation_type': 'real_book_chapter_development_smoke',
              'source_sha256': hashlib.sha256(Path(book['source']).read_bytes()).hexdigest(),
              'dataset_sha256': hashlib.sha256(Path(args.dataset).read_bytes()).hexdigest(),
              'chapter': chapter, 'question_warmup': preparation, 'rows': rows,
              'limitation': 'Agent-authored development cases; pending independent human review. Fixed structure split; no context expansion or chapter fallback; warm question cache; negative empty retrieval is not answer refusal accuracy.'}
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps([{k: v for k, v in row.items() if k != 'rows'} for row in rows], ensure_ascii=False))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
