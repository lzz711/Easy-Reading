"""Opt-in real local OCR check on raster-only Chinese/English PDF pages.

Run after installing requirements-ocr.txt: python -m tests.ocr_smoke
Uses an isolated workspace under artifacts, never the personal library.
"""
import base64
from io import BytesIO
import json
from pathlib import Path
import time

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter

from educator.web import Workspace
from tests.test_book_import import pdf_bytes


def make_scan(path):
    images = []
    lines = [
        ["交互式学习", "机会成本", "机会成本是放弃的最佳替代方案的价值。", "学习时，请用自己的话解释这个概念。"],
        ["Interactive learning", "Explain the idea in your own words.", "Compare the benefits and costs.", "Keep the original page as evidence."],
    ]
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if not font_path.exists():
        raise RuntimeError("Set the fixture font path to an installed CJK TrueType font on this host.")
    for page_lines in lines:
        image = Image.new("RGB", (1600, 2100), "white")
        draw = ImageDraw.Draw(image)
        for index, line in enumerate(page_lines):
            font = ImageFont.truetype(str(font_path), 66 if index == 0 else 47)
            draw.text((100, 180 + index * 130), line, font=font, fill="black")
        images.append(image)
    raster = BytesIO()
    images[0].save(raster, format="PDF", save_all=True, append_images=images[1:], resolution=150)
    scan = PdfReader(BytesIO(raster.getvalue()))
    assert all(not page.extract_text().strip() for page in scan.pages), "Fixture must have no text layer"
    writer = PdfWriter()
    writer.add_page(scan.pages[0])
    writer.add_page(PdfReader(BytesIO(pdf_bytes(("Native text layer stays native",)))).pages[0])
    writer.add_page(scan.pages[1])
    with path.open("wb") as stream:
        writer.write(stream)


def main():
    root = Path("artifacts/ocr-smoke")
    root.mkdir(parents=True, exist_ok=True)
    source = root / "chinese-english-scan.pdf"
    make_scan(source)
    workspace = Workspace(root / "workspace")
    started = time.perf_counter()
    job = workspace.import_jobs.create({"filename": source.name, "content_base64": base64.b64encode(source.read_bytes()).decode("ascii")})
    previous = None
    while job["status"] == "processing":
        if time.perf_counter() - started > 240:
            workspace.import_jobs.action(job["id"], "cancel", {})
            raise RuntimeError("Smoke check exceeded 240 seconds")
        if job.get("message") != previous:
            print(job.get("message"), flush=True)
            previous = job.get("message")
        time.sleep(.5)
        job = workspace.import_jobs.get(job["id"])
    if job["status"] != "review":
        raise RuntimeError(job["message"])
    pages = job["pages"]
    checks = {"chinese_keyword": "机会成本" in pages[0]["text"],
              "chinese_sentence": "最佳替代方案" in pages[0]["text"],
              "english_keyword": "interactive learning" in pages[2]["text"].lower(),
              "native_skipped_ocr": pages[1]["method"] == "text",
              "scans_used_ocr": pages[0]["method"] == pages[2]["method"] == "ocr"}
    if not all(checks.values()):
        write = {"checks": checks, "pages": pages}
        (root / "failed.json").write_text(json.dumps(write, ensure_ascii=False, indent=2), encoding="utf-8")
        raise AssertionError(checks)
    saved = workspace.import_jobs.action(job["id"], "confirm", {"pages": [p["text"] for p in pages]})
    report = {"job_id": job["id"], "book_id": saved["book"]["id"], "checks": checks,
              "elapsed_seconds": round(time.perf_counter() - started, 2), "pages": pages,
              "note": "Real OCR on three synthetic pages; not an accuracy benchmark for real books."}
    (root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"checks": checks, "elapsed_seconds": report["elapsed_seconds"]}), flush=True)


if __name__ == "__main__":
    main()
