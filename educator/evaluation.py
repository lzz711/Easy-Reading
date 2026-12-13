"""Small development-set retrieval evaluation and real-model comparison runner."""
import json
from pathlib import Path
import statistics
import time

from educator.models import ModelClient
from educator.pipeline import run_question
from educator.retrieval import Retriever
from pipeline_utils import atomic_text


def load_cases(dataset: str) -> list[dict]:
    cases = [json.loads(line) for line in Path(dataset).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("评测集不能为空，id 不能重复")
    for case in cases:
        if not isinstance(case.get("question"), str) or not isinstance(case.get("evidence_text"), list):
            raise ValueError("评测项需要 question 和 evidence_text")
    return cases


def evaluate_retrieval(index_path: str, dataset: str, top_k: int = 4) -> dict:
    retriever = Retriever(index_path)
    cases = load_cases(dataset)
    rows, recalls, reciprocal_ranks, negative_success, timings = [], [], [], [], []
    for case in cases:
        started = time.perf_counter()
        hits = retriever.search(case["question"], top_k)
        timings.append((time.perf_counter() - started) * 1000)
        gold = case["evidence_text"]
        if gold:
            # Guard annotation/index mismatch instead of publishing a misleading score.
            if any(not any(text in chunk.text for chunk in retriever.chunks) for text in gold):
                raise ValueError(f"评测项 {case['id']} 的标注证据不在当前索引中")
            found = [any(text in hit["text"] for hit in hits) for text in gold]
            recall = sum(found) / len(found)
            first = next((rank for rank, hit in enumerate(hits, 1) if any(text in hit["text"] for text in gold)), None)
            recalls.append(recall)
            reciprocal_ranks.append(1 / first if first else 0)
            rows.append({"id": case["id"], "recall_at_k": recall, "first_relevant_rank": first,
                         "retrieved_ids": [hit["id"] for hit in hits]})
        else:
            success = not hits
            negative_success.append(success)
            rows.append({"id": case["id"], "empty_retrieval": success, "retrieved_ids": [hit["id"] for hit in hits]})
    return {"evaluation_type": "retrieval_development_fixture", "dataset": str(Path(dataset).resolve()),
            "cases": len(cases), "top_k": top_k, "retriever": "bm25-cjk-bigram",
            "evidence_recall_at_k": statistics.mean(recalls) if recalls else None,
            "mrr": statistics.mean(reciprocal_ranks) if reciprocal_ranks else None,
            "out_of_scope_empty_rate": statistics.mean(negative_success) if negative_success else None,
            "mean_search_ms": statistics.mean(timings), "rows": rows,
            "limitation": "原创小型开发 fixture；没有调用模型，不代表真实书籍检索质量或学习效果。"}


def compare_models(index_path: str, dataset: str, destination: str, top_k: int = 4) -> dict:
    cases = load_cases(dataset)
    client = ModelClient()  # Fail before creating fake results when configuration is absent.
    output = Path(destination)
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for case in cases:
        for mode in ("direct", "rag", "verified"):
            result = run_question(case["question"], index_path, mode, top_k, client=client)
            result["case_id"] = case["id"]
            result["annotation"] = case
            filename = f"{len(rows) + 1:04d}-{mode}.json"
            atomic_text(output / filename, json.dumps(result, ensure_ascii=False, indent=2))
            rows.append({"case_id": case["id"], "mode": mode, "status": result["status"],
                         "model_calls": result["model_calls"], "elapsed_seconds": result["elapsed_seconds"],
                         "artifact": filename})
    summary = {"evaluation_type": "real_model_comparison", "model": client.model,
               "provider": client.provider, "rows": rows,
               "limitation": "记录真实输出、调用次数、token usage 和耗时；回答质量需独立人工标注，学习效果需真人实验。"}
    atomic_text(output / "summary.json", json.dumps(summary, ensure_ascii=False, indent=2))
    return summary
