"""Reproduce the 60-question development run and evaluate a frozen 40-question holdout."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
import hashlib
import json
from statistics import mean

from reading_rag_eval_v2 import (
    EXPERIMENT, K, OUT, ROOT, SET, ModelClient, ModelSettings, Workspace, judge, prepare, write_json,
)
from educator.retrieval import Retriever, tokenize


RUN = EXPERIMENT / "rag100"
HOLDOUT = ROOT / "evals/reading-v2/rag40-holdout.txt"


def chinese_normalizer():
    """Normalize tokenization through Windows NLS while retaining original index chunks."""
    mapping = ctypes.WinDLL("kernel32", use_last_error=True).LCMapStringEx
    mapping.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR, ctypes.c_int,
                        wintypes.LPWSTR, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, wintypes.LPARAM)
    mapping.restype = ctypes.c_int

    def normalized(text):
        args = ("zh-CN", 0x02000000, text, -1)  # LCMAP_SIMPLIFIED_CHINESE
        size = mapping(*args, None, 0, None, None, 0)
        if not size:
            raise ctypes.WinError(ctypes.get_last_error())
        output = ctypes.create_unicode_buffer(size)
        if not mapping(*args, output, size, None, None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return output.value

    return normalized


def chinese_tokenizer():
    normalize = chinese_normalizer()
    return lambda text: tokenize(normalize(text))


class Candidate(Retriever):
    def search(self, query, top_k=4, min_coverage=None, allowed_ids=None):
        floor = self.coverage if min_coverage is None else min_coverage
        hits = super().search(query, top_k, floor, allowed_ids)
        if not hits or not self.relative:
            return hits
        return [row for row in hits if row["score"] >= hits[0]["score"] * self.relative]


def measure(cases, units, retrievers=None):
    rows = []
    for case in cases:
        _, _, baseline, pool = units[case["unit"]]
        base = baseline if retrievers is None else retrievers[case["book_id"]]
        hits = base.search(case["question"], K, allowed_ids={chunk.id for chunk in pool})
        ids = [row["id"] for row in hits]
        gold = {row["id"] for row in case["gold"]}
        matches = len(gold.intersection(ids))
        rows.append({**case, "retrieved_ids": ids, "matches": matches, "recall": matches / len(gold),
                     "f1_at_4": 2 * matches / (K + len(gold))})
    return rows


def summarize(rows):
    matches = sum(row["matches"] for row in rows)
    returned = sum(len(row["retrieved_ids"]) for row in rows)
    return {"questions": len(rows), "matches": matches, "returned": returned,
            "actual_precision": matches / returned if returned else 0,
            "precision_at_4": matches / (K * len(rows)),
            "recall_at_4": mean(row["recall"] for row in rows),
            "f1_at_4": mean(row["f1_at_4"] for row in rows),
            "no_results": sum(not row["retrieved_ids"] for row in rows)}


def groups(rows):
    return {"total": summarize(rows), **{
        book: summarize([row for row in rows if row["book"] == book])
        for book in dict.fromkeys(row["book"] for row in rows)
    }}


def configure(retrievers, coverage, relative):
    for base in retrievers.values():
        base.coverage = coverage
        base.relative = relative


def score_case(workspace, case, client, *, output=RUN, retrieval_mode="bm25"):
    path = output / "candidate-qa" / f"{case['id']}.json"
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["judge"]["status"] != "judge_error":
            return record
        answer = record["answer"]
    else:
        answer = workspace.ask({"book_id": case["book_id"], "chapter_id": case["chapter_id"],
                                "question": case["question"], "retrieval_mode": retrieval_mode, "mode": "verified"})
    record = {"id": case["id"], "book": case["book"], "answer": answer, "judge": judge(client, case, answer)}
    write_json(path, record)
    return record


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa", action="store_true")
    args = parser.parse_args()
    workspace = Workspace(OUT / "workspace")
    dev, units = prepare(workspace)
    holdout, _ = prepare(workspace, HOLDOUT, RUN, 40, 61)
    if len({case["question"] for case in dev + holdout}) != 100:
        raise ValueError("评测集中存在重复问题")
    normalized = chinese_tokenizer()
    retrievers = {
        identity: Candidate(workspace.root / "indexes" / f"{identity}.json", tokenizer=normalized)
        for identity in {case["book_id"] for case in dev}
    }
    tuning = []
    for coverage in (0.20, 0.16, 0.12, 0.10, 0.08):
        for relative in (0.00, 0.25, 0.40, 0.55, 0.70):
            configure(retrievers, coverage, relative)
            measured = groups(measure(dev, units, retrievers))
            tuning.append({"coverage": coverage, "relative": relative, "metrics": measured})
    # Retain candidates meeting precision first, then optimize development-set recall.
    def rank(option):
        metric = option["metrics"]["total"]
        return (metric["actual_precision"] >= 0.80, metric["recall_at_4"], metric["actual_precision"],
                option["coverage"], -option["relative"])

    selected = max(tuning, key=rank)
    hashes = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (SET, HOLDOUT)}
    lock = RUN / "candidate-lock.json"
    lock_data = {"data_hashes": hashes, "selected": selected}
    if lock.exists() and json.loads(lock.read_text(encoding="utf-8")) != lock_data:
        raise ValueError("已锁定的候选已变化，请使用新评测目录")
    write_json(lock, lock_data)
    write_json(RUN / "dev-tuning.json", tuning)
    configure(retrievers, selected["coverage"], selected["relative"])
    comparisons = {}
    for split, cases in (("dev60", dev), ("holdout40", holdout), ("total100", dev + holdout)):
        baseline = measure(cases, units)
        candidate = measure(cases, units, retrievers)
        comparisons[split] = {"baseline": groups(baseline), "candidate": groups(candidate)}
        write_json(RUN / f"{split}-retrieval.json", {"baseline": baseline, "candidate": candidate})
    write_json(RUN / "retrieval-summary.json", comparisons)
    print(json.dumps({"settings": [selected["coverage"], selected["relative"]],
                      "results": {key: {run: group["total"] for run, group in value.items()}
                                  for key, value in comparisons.items()}}, ensure_ascii=False), flush=True)
    if not args.qa:
        return

    client = ModelSettings(ROOT / ".educator/web/model-settings.json").client() or ModelClient()
    workspace.model_settings.client = lambda: client
    workspace.retriever = lambda book: retrievers[book["id"]]
    qa_summary = {}
    with ThreadPoolExecutor(max_workers=6) as workers:
        results = list(workers.map(lambda case: score_case(workspace, case, client), holdout + dev))
    for split, rows in (("holdout40", results[:40]), ("dev60", results[40:]), ("total100", results)):
        qa_summary[split] = {
            "questions": len(rows),
            "grounded_correct": sum(bool(row["judge"].get("answer_correct") and
                                         row["judge"].get("evidence_supports")) for row in rows),
            "unscored": sum(row["judge"]["status"] == "judge_error" for row in rows),
            "context_fallback": sum(bool(row["answer"].get("retrieval", {}).get("context_fallback"))
                                    for row in rows),
        }
    write_json(RUN / "qa-summary.json", {"model": getattr(client, "model", None), "results": qa_summary})
    print(json.dumps(qa_summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
