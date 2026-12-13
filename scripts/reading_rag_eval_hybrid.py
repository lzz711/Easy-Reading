"""Compare BM25 and BM25 + dense RRF on the same frozen chapter questions."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from statistics import mean

from reading_rag_eval_followup import CoverageRetriever, RESULTS, configure
from reading_rag_eval_100 import (
    HOLDOUT, OUT, RUN, ROOT, ModelClient, ModelSettings, Workspace,
    chinese_normalizer, groups, measure, prepare, score_case, write_json,
)
from dotenv import dotenv_values
from educator.vector_search import EmbeddingClient, HybridSearch, VectorCache

OUTPUT = RUN / "hybrid"


class RawHybrid(HybridSearch):
    def search(self, query, top_k=4, allowed_ids=None):
        hits = super().search(query, top_k, allowed_ids, mode="hybrid", expand=False,
                              max_context_chars=1_000_000)
        if self.diagnostics["actual"] != "hybrid":
            raise RuntimeError("混合检索回退：" + " ".join(self.diagnostics["warnings"]))
        return hits


def equal_budget(baseline, hybrid):
    limits = [len(row["retrieved_ids"]) for row in baseline]
    outputs = {}
    for mode, rows in (("bm25", baseline), ("hybrid", hybrid)):
        gold = [{item["id"] for item in row["gold"]} for row in rows]
        rankings = [row["retrieved_ids"] for row in rows]
        matches = [len(ids.intersection(ranking[:limit]))
                   for ids, ranking, limit in zip(gold, rankings, limits)]
        outputs[mode] = {"matches": sum(matches), "returned": sum(limits),
                         "precision": sum(matches) / sum(limits),
                         "macro_recall": mean(hit / len(ids) for hit, ids in zip(matches, gold)),
                         "hit_at_1": sum(bool(ids.intersection(ranking[:1]))
                                         for ids, ranking in zip(gold, rankings))}
    return {"chapters_at_most_4_questions": sum(row["eligible_count"] <= 4 for row in baseline),
            "equal_budget": outputs}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--embedding-env", type=Path)
    parser.add_argument("--qa", action="store_true")
    args = parser.parse_args()
    if args.embedding_env:
        for name, value in dotenv_values(args.embedding_env).items():
            if value and (name.startswith("EDUCATOR_EMBEDDING_") or name == "EDUCATOR_RETRIEVAL_TIMEOUT"):
                os.environ.setdefault(name, value)

    workspace = Workspace(OUT / "workspace")
    dev, units = prepare(workspace)
    held, _ = prepare(workspace, HOLDOUT, RUN, 40, 61)
    cases = dev + held
    normalize = chinese_normalizer()
    retrievers = {identity: CoverageRetriever(workspace.root / "indexes" / f"{identity}.json", normalize)
                  for identity in {case["book_id"] for case in cases}}
    configure(retrievers, json.loads((RESULTS / "settings.json").read_text(encoding="utf-8")))
    baseline = measure(cases, units, retrievers)
    old = json.loads((RESULTS / "retrieval-cases.json").read_text(encoding="utf-8"))["selected"]
    if old != baseline or len(cases) != 100:
        raise ValueError("固定百题与上一轮的基线未能复现")

    embedding = EmbeddingClient()
    cache = VectorCache(OUTPUT / "vectors.sqlite", embedding)
    texts = list(dict.fromkeys(cache.text(chunk) for base in retrievers.values() for chunk in base.chunks))
    queries = list(dict.fromkeys(case["question"] for case in cases))
    print(f"开始准备 {len(texts)} 个原文片段和 {len(queries)} 条问题向量，模型 {embedding.model}", flush=True)
    documents_usage = cache.ensure(texts)
    queries_usage = cache.ensure(queries)
    hybrids = {identity: RawHybrid(base, cache) for identity, base in retrievers.items()}
    hybrid = measure(cases, units, hybrids)
    results = {"bm25": groups(baseline), "hybrid": groups(hybrid), "verified_hybrid_questions": len(hybrid),
               "embedding_model": embedding.model, "embedding_dimensions": embedding.dimensions,
               "indexing_usage": documents_usage, "query_embedding_usage": queries_usage}
    write_json(OUTPUT / "retrieval-summary.json", results)
    write_json(OUTPUT / "retrieval-cases.json", {"bm25": baseline, "hybrid": hybrid})
    write_json(OUTPUT / "equal-budget.json", equal_budget(baseline, hybrid))
    print(json.dumps(results, ensure_ascii=False), flush=True)
    if not args.qa:
        return

    client = ModelSettings(ROOT / ".educator/web/model-settings.json").client() or ModelClient()
    workspace.model_settings.client = lambda: client
    workspace.retriever = lambda book: retrievers[book["id"]]
    workspace.vector_cache = lambda: cache
    with ThreadPoolExecutor(max_workers=6) as workers:
        rows = list(workers.map(lambda case: score_case(
            workspace, case, client, output=OUTPUT, retrieval_mode="hybrid"), cases))
    if any(row["answer"].get("retrieval", {}).get("actual") != "hybrid" for row in rows):
        raise RuntimeError("问答过程中有回退，不能计入混合检索结果。")
    passes = [row for row in rows if row["judge"].get("answer_correct") and row["judge"].get("evidence_supports")]
    qa = {"model": client.model, "questions": len(rows), "grounded_correct": len(passes),
          "unscored": sum(row["judge"]["status"] == "judge_error" for row in rows),
          "failed": [row["id"] for row in rows if row not in passes]}
    write_json(OUTPUT / "qa-summary.json", qa)
    print(json.dumps(qa, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
