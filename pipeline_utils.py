"""Deterministic validation and atomic persistence for the original pipeline."""
import hashlib
import json
import os
from pathlib import Path
import tempfile


def atomic_text(path: str | Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_offset(current: int, following: str | int, total_lines: int) -> int | str:
    if following == "END":
        if not 0 <= current < total_lines:
            raise ValueError("当前章节起点不在原文范围内")
        return "END"
    try:
        value = int(following)
    except (TypeError, ValueError) as exc:
        raise ValueError("下一章位置必须是整数或 END") from exc
    if not current < value < total_lines:
        raise ValueError(f"章节边界无效: {current} -> {value}，原文共 {total_lines} 行")
    return value


def check_source(book_path: str, output_dir: str, has_progress: bool) -> None:
    source = Path(book_path)
    metadata = Path(output_dir) / "source.json"
    fingerprint = hashlib.sha256(source.read_bytes()).hexdigest()
    if has_progress and metadata.exists():
        old = json.loads(metadata.read_text(encoding="utf-8"))
        if old.get("sha256") != fingerprint:
            raise ValueError("原书已经修改，旧章节位置不可复用；请使用新的 --output-dir")
    atomic_text(metadata, json.dumps({"path": str(source.resolve()), "sha256": fingerprint}, ensure_ascii=False, indent=2))


def rebuild_summaries(summary_dir: str, chapters: list[tuple]) -> str:
    parts = []
    for _, _, _, _, filename in chapters:
        source = Path(summary_dir) / filename
        if not source.is_file():
            raise ValueError(f"缺少章节摘要: {filename}，请先完成总结")
        parts.append(source.read_text(encoding="utf-8").rstrip())
    destination = Path(summary_dir) / "all_summaries.md"
    atomic_text(destination, "\n\n".join(parts) + "\n")
    return str(destination)
