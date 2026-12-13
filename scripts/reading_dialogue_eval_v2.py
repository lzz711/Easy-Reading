"""Run the frozen dialogue cases against the actual saved-chat implementation."""

from concurrent.futures import ThreadPoolExecutor
import json

from reading_eval_v2 import EXPERIMENT, ROOT, read_units
from educator.model_settings import ModelSettings
from educator.models import ModelClient
from educator.web import Workspace
from pipeline_utils import atomic_text


def main():
    cases = json.loads((ROOT / "evals/reading-v2/dialogue.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "evals/reading-v2/morning-blossoms.json").read_text(encoding="utf-8"))
    workspace = Workspace(EXPERIMENT / "dialogue-workspace")
    settings = ModelSettings(ROOT / ".educator/web/model-settings.json")
    client = settings.client() or ModelClient()
    workspace.model_settings.client = lambda: client
    contents = "\n\n".join(f"## {unit['title']}\n\n{text}" for unit, text in read_units(manifest))
    book = next((item for item in workspace.books() if item["title"] == manifest["book"]), None)
    if book is None:
        book = workspace.import_book("朝花夕拾.md", "# 朝花夕拾\n\n" + contents)
    chapter = next(row for row in workspace.chapters(workspace.book(book["id"]))
                   if "山海经" in row["title"] or "山海經" in row["title"])

    def run(case):
        identity, expected_route, question, criterion = case
        path = EXPERIMENT / "dialogue" / f"{identity}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        session = workspace.conversations.create({"book_id": book["id"], "chapter_id": chapter["id"]})
        result = workspace.conversations.send(session["id"], {
            "question": question, "request_id": f"eval-v2-{identity}", "expected_turns": 0,
            "reference_chapter": True, "retrieval_mode": "bm25",
        })["turns"][-1]["result"]
        status = result["status"]
        route_correct = result.get("retrieval_scope") == "selected_chapter" if expected_route == "book" else status == expected_route
        wire = {"id": identity, "expected": expected_route, "question": question, "criterion": criterion,
                "route_correct": route_correct, "result": result}
        atomic_text(path, json.dumps(wire, ensure_ascii=False, indent=2) + "\n")
        return wire

    with ThreadPoolExecutor(max_workers=3) as pool:
        for row in pool.map(run, cases):
            print(row["id"], row["result"]["status"], row["route_correct"], flush=True)


if __name__ == "__main__":
    main()
