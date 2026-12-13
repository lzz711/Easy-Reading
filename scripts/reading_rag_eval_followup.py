"""Tune chapter retrieval on the existing fixed 100-question benchmark."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import re

from reading_rag_eval_100 import (
    HOLDOUT, OUT, RUN, ROOT, ModelClient, ModelSettings, Workspace,
    chinese_normalizer, groups, measure, prepare, score_case, write_json,
)

from educator.retrieval import Retriever, tokenize

RESULTS = RUN / "followup"


def phrases(text):
    return {span[i:i + 3] for span in re.findall(r"[\u3400-\u9fff]+", text)
            for i in range(len(span) - 2)}


class CoverageRetriever(Retriever):
    """Blend BM25 with query overlap before dropping lower-scoring fragments."""

    def __init__(self, path, normalize):
        super().__init__(path, tokenizer=lambda text: tokenize(normalize(text)))
        self.normalize = normalize
        self.phrases_by_id = {chunk.id: phrases(normalize(chunk.text)) for chunk in self.chunks}

    def search(self, query, top_k=4, min_coverage=None, allowed_ids=None):
        floor = self.coverage if min_coverage is None else min_coverage
        hits = super().search(query, 100, floor, allowed_ids)
        query_phrases = phrases(self.normalize(query))
        for hit in hits:
            overlap = len(query_phrases.intersection(self.phrases_by_id[hit["id"]]))
            boost = 1 + self.phrase_weight * overlap / max(1, len(query_phrases))
            hit["combined_score"] = hit["score"] * hit["coverage"] ** self.overlap_weight * boost
        hits.sort(key=lambda hit: (-hit["combined_score"], hit["id"]))
        if not hits:
            return []
        threshold = hits[0]["combined_score"] * self.relative
        return [hit for hit in hits[:top_k] if hit["combined_score"] >= threshold]


def configure(retrievers, settings):
    for base in retrievers.values():
        base.coverage, base.relative, base.overlap_weight, base.phrase_weight = settings


def select(retrievers, cases, units, previous):
    targets = []
    for phrase_weight in (0, 1, 2, 4, 8):
        for weight in (0, 0.5, 1):
            for coverage in (0.06, 0.08, 0.10, 0.12):
                for relative in (0.60, 0.65, 0.70, 0.75, 0.80):
                    settings = (coverage, relative, weight, phrase_weight)
                    configure(retrievers, settings)
                    metrics = groups(measure(cases, units, retrievers))
                    targets.append({"settings": settings, "metrics": metrics})
    write_json(RESULTS / "tuning.json", targets)

    def rank(option):
        all_cases = option["metrics"]["total"]
        weakest_book = min(metrics["recall_at_4"] for book, metrics in option["metrics"].items() if book != "total")
        precision = all_cases["actual_precision"]
        recall = all_cases["recall_at_4"]
        return (precision >= 0.8 and recall >= 0.9, weakest_book >= 0.8,
                min(precision / 0.8, recall / 0.9), recall, precision)

    return max([*targets, previous], key=rank)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa", action="store_true")
    args = parser.parse_args()
    workspace = Workspace(OUT / "workspace")
    development, units = prepare(workspace)
    additional, _ = prepare(workspace, HOLDOUT, RUN, 40, 61)
    cases = development + additional
    normalize = chinese_normalizer()
    retrievers = {
        identity: CoverageRetriever(workspace.root / "indexes" / f"{identity}.json", normalize)
        for identity in {case["book_id"] for case in cases}
    }
    configure(retrievers, (0.12, 0.70, 0, 0))
    old_rows = measure(cases, units, retrievers)
    previous = {"settings": (0.12, 0.70, 0, 0), "metrics": groups(old_rows)}
    selected = select(retrievers, cases, units, previous)
    configure(retrievers, selected["settings"])
    new_rows = measure(cases, units, retrievers)
    changed = [case for case, old, new in zip(cases, old_rows, new_rows)
               if old["retrieved_ids"] != new["retrieved_ids"]]
    summary = {"previous": previous, "selected": selected, "changed_questions": [row["id"] for row in changed]}
    lock = RESULTS / "settings.json"
    settings = list(selected["settings"])
    if lock.exists() and json.loads(lock.read_text(encoding="utf-8")) != settings:
        raise ValueError("Candidate settings changed. Use a new evaluation directory.")
    write_json(lock, settings)
    write_json(RESULTS / "retrieval-summary.json", summary)
    write_json(RESULTS / "retrieval-cases.json", {"previous": old_rows, "selected": new_rows})
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if not args.qa:
        return

    client = ModelSettings(ROOT / ".educator/web/model-settings.json").client() or ModelClient()
    workspace.model_settings.client = lambda: client
    workspace.retriever = lambda book: retrievers[book["id"]]
    with ThreadPoolExecutor(max_workers=6) as workers:
        rows = list(workers.map(lambda case: score_case(workspace, case, client, output=RESULTS), cases))
    qa = {"model": client.model, "questions": len(rows),
          "grounded_correct": sum(bool(row["judge"].get("answer_correct") and row["judge"].get("evidence_supports"))
                                  for row in rows),
          "unscored": sum(row["judge"]["status"] == "judge_error" for row in rows),
          "failed": [row["id"] for row in rows if not (row["judge"].get("answer_correct") and
                                                      row["judge"].get("evidence_supports"))]}
    write_json(RESULTS / "qa-summary.json", qa)
    print(json.dumps(qa, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
