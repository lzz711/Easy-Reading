import argparse
import json
from pathlib import Path
import sys

from educator.evaluation import compare_models, evaluate_retrieval
from educator.pipeline import render_markdown, run_question
from educator.retrieval import build_index, Retriever
from pipeline_utils import atomic_text


def main() -> int:
    parser = argparse.ArgumentParser(description="Educator: 原文检索、讲解与核验")
    commands = parser.add_subparsers(dest="command", required=True)
    indexing = commands.add_parser("index", help="为选定 Markdown 原书建立本地索引")
    indexing.add_argument("books", nargs="+")
    indexing.add_argument("--output", default=".educator/index.json")
    indexing.add_argument("--chunk-chars", type=int, default=1800)
    indexing.add_argument("--strategy", choices=["legacy", "fixed", "recursive", "structure"], default="structure")
    indexing.add_argument("--overlap", type=int, default=200)
    vectors = commands.add_parser("vectors", help="显式向量化已确认原书；缓存可复用、断点可继续")
    vectors.add_argument("--index", default=".educator/index.json")
    vectors.add_argument("--cache", default=".educator/vectors.sqlite")
    experiment = commands.add_parser("retrieval-compare", help="使用原书证据位置比较三种切分与检索")
    experiment.add_argument("source")
    experiment.add_argument("--dataset", default="evals/retrieval-dev.jsonl")
    experiment.add_argument("--output", default="artifacts/retrieval-comparison")
    experiment.add_argument("--strategies", nargs="+", choices=["fixed", "recursive", "structure"], default=["fixed", "recursive", "structure"])
    experiment.add_argument("--modes", nargs="+", choices=["bm25", "hybrid", "hybrid_rerank"], default=["bm25"])
    experiment.add_argument("--chunk-chars", type=int, default=1800)
    experiment.add_argument("--overlap", type=int, default=200)
    experiment.add_argument("--context-chars", type=int, default=8000)
    experiment.add_argument("--top-k", type=int, default=4)
    search = commands.add_parser("search", help="无需模型的原文检索")
    search.add_argument("question")
    search.add_argument("--index", default=".educator/index.json")
    search.add_argument("--top-k", type=int, default=4)
    ask = commands.add_parser("ask", help="原文问答，默认讲解 Agent + 核验 Agent")
    ask.add_argument("question")
    ask.add_argument("--index", default=".educator/index.json")
    ask.add_argument("--top-k", type=int, default=4)
    ask.add_argument("--mode", choices=["direct", "rag", "verified"], default="verified")
    ask.add_argument("--dry-run", action="store_true", help="仅检索，不调用模型")
    ask.add_argument("--output", help="保存 JSON 和 Markdown 到该目录")
    evaluation = commands.add_parser("eval", help="运行离线检索评测")
    evaluation.add_argument("--index", default=".educator/index.json")
    evaluation.add_argument("--dataset", default="evals/retrieval-dev.jsonl")
    evaluation.add_argument("--top-k", type=int, default=4)
    evaluation.add_argument("--output", default="artifacts/retrieval-eval.json")
    comparison = commands.add_parser("compare", help="调用真实模型运行 direct/rag/verified 对照")
    comparison.add_argument("--index", default=".educator/index.json")
    comparison.add_argument("--dataset", default="evals/retrieval-dev.jsonl")
    comparison.add_argument("--top-k", type=int, default=4)
    comparison.add_argument("--output", default="artifacts/model-comparison")
    commands.add_parser("doctor", help="检查依赖、配置是否存在（不显示密钥）")
    args = parser.parse_args()
    try:
        if args.command == "index":
            print(json.dumps(build_index(args.books, args.output, args.chunk_chars, args.strategy, args.overlap), ensure_ascii=False, indent=2))
        elif args.command == "vectors":
            from educator.vector_search import EmbeddingClient, VectorCache
            base = Retriever(args.index)
            cache = VectorCache(args.cache, EmbeddingClient())
            report = cache.ensure([cache.text(chunk) for chunk in base.chunks], lambda done, total: print(f"{done}/{total}", file=sys.stderr))
            print(json.dumps(report, ensure_ascii=False, indent=2))
        elif args.command == "retrieval-compare":
            from educator.retrieval_benchmark import benchmark
            report = benchmark(args.source, args.dataset, args.output, args.strategies, args.modes,
                               args.chunk_chars, args.overlap, args.context_chars, args.top_k)
            print(json.dumps({"report": str(Path(args.output).resolve() / "report.json"), "runs": len(report["rows"])}, ensure_ascii=False))
        elif args.command == "search":
            print(json.dumps(Retriever(args.index).search(args.question, args.top_k), ensure_ascii=False, indent=2))
        elif args.command == "ask":
            result = run_question(args.question, args.index, args.mode, args.top_k, args.dry_run)
            if args.output:
                output = Path(args.output)
                atomic_text(output / "answer.json", json.dumps(result, ensure_ascii=False, indent=2))
                atomic_text(output / "answer.md", render_markdown(result))
            print(render_markdown(result))
            if result["status"] in {"verification_failed", "model_error"}:
                return 2
        elif args.command == "eval":
            report = evaluate_retrieval(args.index, args.dataset, args.top_k)
            atomic_text(args.output, json.dumps(report, ensure_ascii=False, indent=2))
            print(json.dumps({key: value for key, value in report.items() if key != "rows"}, ensure_ascii=False, indent=2))
        elif args.command == "compare":
            report = compare_models(args.index, args.dataset, args.output, args.top_k)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if any(row["status"] == "model_error" for row in report["rows"]):
                return 2
        else:
            import importlib.util
            from educator.models import ModelClient
            checks = {"python": sys.version.split()[0], "local_retrieval": True,
                      "claude_sdk_installed": importlib.util.find_spec("claude_agent_sdk") is not None}
            try:
                client = ModelClient()
                checks.update({"model_configured": True, "provider": client.provider,
                               "model": client.model, "live_model_tested": False})
            except ValueError as exc:
                checks.update({"model_configured": False, "message": str(exc)})
            print(json.dumps(checks, ensure_ascii=False, indent=2))
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
