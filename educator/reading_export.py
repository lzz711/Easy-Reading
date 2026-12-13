"""Render a bounded local Markdown export as an editable Word document."""
from pathlib import Path
import shutil
import subprocess

REFERENCE = Path(__file__).resolve().parents[1] / "frontend" / "export-reference.docx"


def word_document(markdown):
    if not isinstance(markdown, str) or not markdown.strip() or len(markdown.encode("utf-8")) > 4_000_000:
        raise ValueError("导出内容为空或过大，请缩小章节范围")
    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise ValueError("Word 导出需要本机安装 Pandoc。安装后重新启动 Easy-Reading。")
    try:
        result = subprocess.run(
            [pandoc, "--sandbox", "--from=markdown-raw_html-raw_tex", "--to=docx",
             "--output=-", "--reference-doc", str(REFERENCE)],
            input=markdown.encode("utf-8"), capture_output=True, timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Word 导出未完成，请重试或缩小章节范围") from error
    if result.returncode or not result.stdout.startswith(b"PK"):
        raise ValueError("Word 导出失败，请改用 Markdown 或检查 Pandoc 安装")
    return result.stdout
