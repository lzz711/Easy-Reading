"""Audit saved evaluation data without calling models or changing labels."""
import argparse
from collections import Counter
import csv
from datetime import date
import hashlib
import io
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from educator.eval_lab import load_suite, save
from pipeline_utils import atomic_text


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def distribution(cases):
    return {
        "count": len(cases),
        "chapters": dict(Counter(str(c["chapter_id"]) for c in cases)),
        "categories": dict(Counter(c["category"] for c in cases)),
        "languages": dict(Counter(c["language"] for c in cases)),
        "answerable": sum(c["answerable"] for c in cases),
        "unanswerable": sum(not c["answerable"] for c in cases),
        "with_history": sum(bool(c["history"]) for c in cases),
        "annotation_status": dict(Counter(c["annotation_status"] for c in cases)),
    }


def write_csv(path, rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    atomic_text(path, "\ufeff" + out.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--package", type=Path, default=ROOT / "evals/wealth-v1")
    parser.add_argument("--run", type=Path, default=ROOT / "artifacts/eval-lab/pilot")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/eval-lab/interview")
    args = parser.parse_args()
    manifest, cases = load_suite(args.package)
    by_id = {c["id"]: c for c in cases}
    retrieval = read(args.run / "retrieval-report.json")
    answer_report = read(args.run / "answer-report.json")
    run = read(args.run / "run.json")
    snapshot = read(args.run / "cases.json")
    ledger = read(args.run / "call-ledger.json")
    answers = [read(p) for p in sorted((args.run / "answers").glob("*.json"))]
    fingerprint = manifest["_fingerprint"]
    if retrieval["dataset_fingerprint"] != fingerprint or run["config"]["dataset_fingerprint"] != fingerprint:
        raise ValueError("Saved run and current dataset differ; audit separately before comparing.")
    if answer_report["run_id"] != run["run_id"] or any(a["run_id"] != run["run_id"] for a in answers):
        raise ValueError("Answer artifacts contain different runs.")
    if snapshot != [by_id[c["id"]] for c in snapshot]:
        raise ValueError("Saved case snapshot differs from current labels.")
    ids = run["config"]["case_ids"]
    if retrieval["case_ids"] != ids or {c["id"] for c in snapshot} != set(ids):
        raise ValueError("Retrieval and generation use different case sets.")
    expected = {(cid, mode) for cid in ids for mode in ("direct", "rag", "verified")}
    if len(answers) != len(expected) or {(a["case_id"], a["mode"]) for a in answers} != expected:
        raise ValueError("Missing or duplicated per-case answers.")
    if len(ledger) != answer_report["ledger_calls"]:
        raise ValueError("Call ledger count differs from saved report.")

    dev = [c for c in cases if c["split"] == "dev"]
    test = [c for c in cases if c["split"] == "test"]
    pilot = [by_id[cid] for cid in ids]
    overlap = [t["id"] for t in test if any(
        t["chapter_id"] == d["chapter_id"] and any(
            max(a, c) < min(b, e) for a, b in t["evidence_spans"] for c, e in d["evidence_spans"]
        ) for d in dev
    )]
    retrieval_rows = []
    for row in retrieval["rows"]:
        records = row["cases"]
        positive = [r for r in records if r["answerable"]]
        negative = [r for r in records if not r["answerable"]]
        coverage = statistics.mean(r["coverage"] for r in positive)
        if abs(coverage - row["candidate_evidence_coverage"]) > 1e-12:
            raise ValueError("Coverage summary differs from per-case records.")
        retrieval_rows.append({
            **{k: v for k, v in row.items() if k != "cases"},
            "answerable_n": len(positive), "unanswerable_n": len(negative),
            "token_counters": sorted({r["retrieval"]["token_counter"] for r in records}),
            "by_language_answerable_only": {
                language: {"n": len(subset), "mean_coverage": statistics.mean(r["coverage"] for r in subset)}
                for language in sorted({by_id[r["case_id"]]["language"] for r in positive})
                if (subset := [r for r in positive if by_id[r["case_id"]]["language"] == language])
            },
        })
    for group in answer_report["groups"]:
        selected = [a for a in answers if a["mode"] == group["mode"]]
        calls = sum(a["ledger_end"] - a["ledger_start"] for a in selected)
        if calls != group["actual_model_calls"] or len(selected) != group["answers"]:
            raise ValueError("Generation summary differs from saved answers.")

    inputs = [args.package / "manifest.json", args.package / "dev.jsonl", args.package / "test.jsonl",
              args.run / "retrieval-report.json", args.run / "answer-report.json", args.run / "run.json",
              args.run / "cases.json", args.run / "call-ledger.json", *sorted((args.run / "answers").glob("*.json"))]
    audit = {
        "kind": "saved_evaluation_data_audit_not_new_model_evaluation",
        "as_of": args.as_of.isoformat(), "dataset_fingerprint": fingerprint,
        "source": manifest["source"], "source_sha256": manifest["source_sha256"],
        "dataset": {"all": distribution(cases), "dev": distribution(dev), "test": distribution(test), "pilot": distribution(pilot)},
        "split_checks": {
            "shared_concept_groups": sorted({c["concept_group"] for c in dev} & {c["concept_group"] for c in test}),
            "test_cases_with_any_dev_evidence_character_overlap": overlap,
            "test_case_ids_in_this_run": [cid for cid in ids if by_id[cid]["split"] == "test"],
            "note": "Character overlap is a dependency warning, not proof of model-output leakage; no semantic deduplication was performed.",
        },
        "retrieval": {"settings": retrieval["settings"], "query_cache_state": retrieval["query_cache_state"], "rows": retrieval_rows},
        "generation": {k: answer_report[k] for k in ["run_id", "config", "groups", "ledger_calls", "unknown_or_failed_calls", "unattributed_model_calls", "cost_note"]},
        "limitations": [
            "All candidate labels still require independent human review; semantic correctness is not certified by exact span matching.",
            "Pilot items are selected development cases, not a random sample of real users; generated variants are paired outputs, not independent questions.",
            "Most questions are Chinese over an English public-domain source; one English answerable pilot item cannot establish language effects.",
            "Chapter is supplied in advance; this does not evaluate chapter routing or whole-library search.",
            "The three preset histories are neutral fixtures; only one occurs in this pilot, and none occurs in the candidate test split.",
            "Recorded token counter is utf8_bytes_conservative, not the provider's native tokenizer; warm search latency excludes query prewarming.",
            "Verifier status and citation ID validity are not human correctness or semantic citation support.",
            "Same-book and source-passage dependencies remain; public-book model training exposure is unknown.",
        ],
        "input_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in inputs},
    }
    args.output.mkdir(parents=True, exist_ok=True)
    save(args.output / "data-audit.json", audit)
    write_csv(args.output / "retrieval-results.csv", [
        {k: v for k, v in r.items() if k not in {"token_counters", "by_language_answerable_only"}} for r in retrieval_rows
    ])
    write_csv(args.output / "answer-results.csv", [{
        "case_id": a["case_id"], "mode": a["mode"], "item_id": a["item_id"],
        "answerable_candidate_label": by_id[a["case_id"]]["answerable"],
        "system_status_not_human_grade": a["result"]["status"],
        "model_calls": a["ledger_end"] - a["ledger_start"],
        "elapsed_seconds": a["result"]["elapsed_seconds"],
        "human_correctness_0_to_2": "", "reviewer": "",
    } for a in answers])
    write_csv(args.output / "dev-question-inventory.csv", [{
        "id": c["id"], "chapter": c["chapter_title"], "category": c["category"],
        "language": c["language"], "question": c["question"],
        "answerable_candidate_label": c["answerable"], "annotation_status": c["annotation_status"],
        "required_points": " | ".join(c["required_points"]), "pilot": c["id"] in ids,
    } for c in dev])
    print(json.dumps({"as_of": audit["as_of"], "cases": len(cases), "pilot_questions": len(ids),
                      "pilot_answerable": distribution(pilot)["answerable"], "answers": len(answers),
                      "model_calls": len(ledger), "output": str(args.output)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
