"""Compare context assembly only, using frozen, separate D2L probe labels."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from educator.context import TokenCounter
from educator.retrieval_benchmark import merge_spans, span_coverage
from educator.vector_search import HybridSearch
from educator.web import Workspace


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', default='evals/context-assembly-v1/cases.jsonl')
    parser.add_argument('--output', default='artifacts/context-assembly-v1')
    args = parser.parse_args()
    dataset = Path(args.dataset)
    manifest = json.loads(dataset.with_name('manifest.json').read_text(encoding='utf-8'))
    if sha(dataset) != manifest['dataset_sha256']:
        raise ValueError('冻结数据集指纹不匹配')
    cases = [json.loads(line) for line in dataset.read_text(encoding='utf-8').splitlines()]
    workspace = Workspace()
    book = workspace.book(manifest['book_id'])
    source = Path(book['source'])
    if sha(source) != manifest['source_sha256']:
        raise ValueError('冻结书籍指纹不匹配')
    text = source.read_text(encoding='utf-8-sig')
    lines = text.splitlines(keepends=True)
    base = workspace.retriever(book)
    counter = TokenCounter()
    rows = []
    for case in cases:
        chapter = workspace.chapter(book, case['chapter_id'])
        lo = sum(map(len, lines[:chapter['start_line'] - 1]))
        hi = sum(map(len, lines[:chapter['end_line']]))
        allowed = {c.id for c in base.chunks if c.chapter_id == chapter['id']}
        assert all(lo <= a < b <= hi and text[a:b] == quote
                   for (a, b), quote in zip(case['gold_spans'], case['evidence_text']))
        outputs, times = {}, {'legacy': [], 'chapter_v1': []}
        # Alternate order; construction/indexing and token counting are excluded.
        # Local OS file cache remains uncontrolled, not end-to-end user latency.
        for repeat in range(5):
            for method in (('legacy', 'chapter_v1') if repeat % 2 == 0 else ('chapter_v1', 'legacy')):
                engine = HybridSearch(base)
                start = time.perf_counter()
                hits = engine.search(case['question'], 4, allowed, 'bm25', True, 8000,
                                     {str(source): (lo, hi)} if method == 'chapter_v1' else None)
                times[method].append((time.perf_counter() - start) * 1000)
                outputs[method] = (hits, engine.diagnostics)
        for method, (hits, diagnostics) in outputs.items():
            spans = [(h['start_char'], h['end_char']) for h in hits]
            assert all(lo <= a < b <= hi for a, b in spans)
            assert all(text[h['start_char']:h['end_char']] == h['text'] for h in hits)
            chars = sum(len(h['text']) for h in hits)
            assert chars <= 8000
            duplicates = chars - sum(b - a for a, b in merge_spans(spans))
            if method == 'chapter_v1':
                assert duplicates == 0
            coverages = [span_coverage([span], spans) for span in case['gold_spans']]
            rows.append({'id': case['id'], 'split': case['split'], 'chapter_id': chapter['id'],
                         'question': case['question'], 'answerable': case['answerable'], 'method': method,
                         'coverage': statistics.mean(coverages) if coverages else None,
                         'complete_evidence': all(c >= .999999 for c in coverages) if coverages else None,
                         'nonempty_retrieval': bool(hits), 'retrieved_spans': spans,
                         'context_chars': chars, 'duplicate_chars': duplicates,
                         'text_estimated_tokens': counter.count('\n'.join(h['text'] for h in hits)),
                         'timings_ms': times[method], 'diagnostics': diagnostics})
    aggregates = []
    for split in ('dev', 'holdout'):
        for method in ('legacy', 'chapter_v1'):
            group = [r for r in rows if r['split'] == split and r['method'] == method]
            positive = [r for r in group if r['answerable']]
            negative = [r for r in group if not r['answerable']]
            timings = sorted(t for r in group for t in r['timings_ms'])
            aggregates.append({'split': split, 'method': method, 'n': len(group),
                               'positive_n': len(positive), 'negative_n': len(negative),
                               'mean_evidence_coverage': statistics.mean(r['coverage'] for r in positive),
                               'complete_evidence_n': sum(r['complete_evidence'] for r in positive),
                               'negative_nonempty_n': sum(r['nonempty_retrieval'] for r in negative),
                               'positive_mean_context_chars': statistics.mean(r['context_chars'] for r in positive),
                               'positive_mean_text_estimated_tokens': statistics.mean(r['text_estimated_tokens'] for r in positive),
                               'duplicate_chars': sum(r['duplicate_chars'] for r in group),
                               'mean_search_ms': statistics.mean(timings),
                               'p95_search_ms': timings[math.ceil(len(timings)*.95)-1]})
    report = {'manifest': manifest, 'dataset_path': str(dataset), 'token_estimator': counter.name,
              'configuration': {'mode': 'bm25', 'top_k': 4, 'candidate_pool': 30,
                                'context_budget_chars': 8000, 'neighbor_margin': 350,
                                'repetitions': 5, 'chapter_beginning_fallback': False},
              'model_api_calls': 0, 'billed_tokens': 0, 'human_review_count': 0,
              'algorithm_sha256': sha('educator/evidence_context.py'),
              'summary': aggregates, 'rows': rows,
              'limitations': [manifest['limitations'],
                  'Only keyword mode measured: full book semantic index not prepared; no hybrid benefit claimed.',
                  'Evidence coverage is span recall, not answer correctness, faithfulness, or learning benefit.',
                  'Equal character caps, not equal actual token counts. Text estimates exclude prompt/metadata/output.',
                  'Timing is local retrieval with warm OS cache, excluding index build/wrapper/model; not end-to-end latency.',
                  'Main web no-hit chapter-beginning fallback is excluded to isolate retrieval assembly.']}
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    md = [f"# 章节证据组装对照 / 标注 v{manifest['version']}", '', '20道机制探针题：按阅读单元预分dev 10题、holdout 10题，各含8道可答题和2道域外题。标注由AI拟定，人工复核0；原D2L-v1数据和结果不变。', '',
          '比较同一结构分块、章节过滤、BM25 Top30、最多4证据、8000字符上限；仅改变证据组装。没有调用模型。', '',
          '| 集合 | 组装 | 标注证据字符覆盖 | 完整覆盖题/可答题 | 重复字符 | 平均原文字符/可答题 | 平均估算文本token | 检索均值/P95 ms |',
          '|---|---|---:|---:|---:|---:|---:|---:|']
    for s in aggregates:
        md.append(f"| {s['split']} | {s['method']} | {s['mean_evidence_coverage']:.1%} | {s['complete_evidence_n']}/{s['positive_n']} | {s['duplicate_chars']} | {s['positive_mean_context_chars']:.0f} | {s['positive_mean_text_estimated_tokens']:.0f} | {s['mean_search_ms']:.2f}/{s['p95_search_ms']:.2f} |")
    md += ['', '## 使用边界', '', *['- ' + item for item in report['limitations']], '',
           f'逐题问题、标注原文区间与引用文本见 {dataset}；完整逐题对照、耗时和指纹见同目录report.json。', '',
           '重复字符=返回片段总字符数减去原文区间并集长度。完整覆盖题=该题所有已标注证据区间均被100%覆盖。覆盖率按每条金标准区间比例求题内平均，再按题平均；它不证明参考答案的必要要点已完整标注。', '',
           '负例仅记录是否检索到内容；检索到相似内容不等于错误作答，空检索也不等于正确拒答。原保留集已曝光，后续调参或修订标注均不能将其当作新的独立测试集。']
    (output / 'REPORT.md').write_text('\n'.join(md) + '\n', encoding='utf-8')
    print(json.dumps(aggregates, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
