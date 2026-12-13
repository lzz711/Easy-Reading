"""Compare splitting and search with source-span labels independent of chunk IDs."""
import hashlib
import json
import math
from pathlib import Path
import statistics
import time

from educator.chunking import STRATEGIES
from educator.evaluation import load_cases
from educator.retrieval import build_index, Retriever
from educator.vector_search import EmbeddingClient, VectorCache, HybridSearch, Reranker
from pipeline_utils import atomic_text


def merge_spans(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def span_coverage(gold, retrieved):
    size = sum(end - start for start, end in gold)
    covered = sum(max(0, min(end, b) - max(start, a)) for start, end in gold for a, b in merge_spans(retrieved))
    return covered / size if size else 0


def annotations(source, dataset):
    text = Path(source).read_text(encoding="utf-8-sig")
    cases = load_cases(dataset)
    for case in cases:
        labels = case.get("evidence_spans")
        if labels is None:
            labels = []
            for snippet in case["evidence_text"]:
                start = text.find(snippet)
                if not snippet or start < 0 or text.find(snippet, start + 1) >= 0:
                    raise ValueError(f"{case['id']} 证据必须唯一，或提供明确 evidence_spans")
                labels.append([start, start + len(snippet)])
        if any(not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int for n in pair)
               or not 0 <= pair[0] < pair[1] <= len(text) for pair in labels):
            raise ValueError("证据位置超出原文")
        case["gold_spans"] = labels
    return cases


def benchmark(source, dataset, output, strategies=STRATEGIES, modes=("bm25",), max_chars=1800, overlap=200,
              context_chars=8000, top_k=4, expand=False, cache_path=None):
    source, output = Path(source).resolve(), Path(output)
    output.mkdir(parents=True, exist_ok=True)
    cases = annotations(source, dataset)
    client = EmbeddingClient() if any(mode != "bm25" for mode in modes) else None
    cache = VectorCache(cache_path or output / "vectors.sqlite", client) if client else None
    warmup_started = time.perf_counter()
    warmup = cache.ensure([case["question"] for case in cases]) if cache else {"api_calls": 0, "usage": {}}
    warmup["elapsed_seconds"] = round(time.perf_counter() - warmup_started, 3)
    builds = {}
    rows = []
    for strategy in strategies:
        destination = output / f"index-{strategy}.json"
        build_index([source], destination, max_chars, strategy, overlap)
        base = Retriever(destination)
        build_stats = cache.ensure([cache.text(chunk) for chunk in base.chunks]) if cache else {"api_calls": 0, "usage": {}}
        builds[strategy] = build_stats
        for mode in modes:
            engine = HybridSearch(base, cache, Reranker() if mode == "hybrid_rerank" else None)
            scores, reciprocal, negatives, timings, per_case = [], [], [], [], []
            actual_modes = set()
            for case in cases:
                scope = case.get("chapter_lines")
                allowed = {chunk.id for chunk in base.chunks if chunk.start_line >= scope[0] and chunk.end_line <= scope[1]} if scope else None
                started = time.perf_counter()
                hits = engine.search(case["question"], top_k, allowed, mode, expand, context_chars)
                timings.append((time.perf_counter() - started) * 1000)
                actual_modes.add(engine.diagnostics["actual"])
                spans = [(hit["start_char"], hit["end_char"]) for hit in hits]
                gold = case["gold_spans"]
                if gold:
                    coverage = statistics.mean(span_coverage([label], spans) for label in gold)
                    scores.append(coverage)
                    # Complete-evidence reciprocal rank supports evidence split across chunks.
                    rank = next((i for i in range(1, len(spans) + 1) if all(span_coverage([label], spans[:i]) >= .999999 for label in gold)), None)
                    reciprocal.append(1 / rank if rank else 0)
                else:
                    negatives.append(not hits)
                    coverage = None
                per_case.append({"id": case["id"], "evidence_character_coverage": coverage,
                                 "retrieved_spans": spans, "retrieval": engine.diagnostics,
                                 "context_chars": sum(len(hit["text"]) for hit in hits)})
            rows.append({"strategy": strategy, "requested_mode": mode, "actual_modes": sorted(actual_modes),
                         "valid_for_requested_mode": actual_modes == {mode}, "chunks": len(base.chunks),
                         "build_stats_reference": strategy, "mean_evidence_character_coverage": statistics.mean(scores) if scores else None,
                         "complete_evidence_mrr": statistics.mean(reciprocal) if reciprocal else None,
                         "negative_empty_rate": statistics.mean(negatives) if negatives else None,
                         "mean_search_ms": statistics.mean(timings), "p95_search_ms": sorted(timings)[max(0, math.ceil(len(timings) * .95) - 1)],
                         "cases": per_case})
    report = {"evaluation_type": "retrieval_strategy_development", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "dataset_sha256": hashlib.sha256(Path(dataset).read_bytes()).hexdigest(), "source": str(source),
              "settings": {"max_chars": max_chars, "overlap": overlap, "context_chars": context_chars, "top_k": top_k,
                           "expand": expand, "length_unit": "characters, not tokens"},
              "query_warmup": warmup, "query_cache_state": "warm_for_all_groups", "index_builds": builds,
              "labels": [{"id": case["id"], "spans": case["gold_spans"]} for case in cases], "rows": rows,
              "limitation": "开发集检索实验；字符预算不等于 token 预算；重排/向量失败会标记对照无效；不代表教学效果。"}
    atomic_text(output / "report.json", json.dumps(report, ensure_ascii=False, indent=2))
    summary = ["# 切分与检索对照", "", "字符预算对照；问题向量统一预热缓存。开发集结果，不代表真实书籍或学习效果。", "",
               "| 切分 | 请求检索 | 对照有效 | 块数 | 证据字符覆盖 | 完整证据 MRR | 平均毫秒 |", "|---|---|---|---:|---:|---:|---:|"]
    for row in rows:
        summary.append(f"| {row['strategy']} | {row['requested_mode']} | {row['valid_for_requested_mode']} | {row['chunks']} | {row['mean_evidence_character_coverage']} | {row['complete_evidence_mrr']} | {row['mean_search_ms']:.2f} |")
    atomic_text(output / "report.md", "\n".join(summary) + "\n")
    return report
