"""Deterministic character-based experiments with exact normalized-source spans."""
from bisect import bisect_right
import hashlib
from pathlib import Path
import re
from educator.source_spans import line_starts as source_line_starts

STRATEGIES = ("fixed", "recursive", "structure")
CHUNKING_VERSION = 2


def chunk_source(source, max_chars=1800, overlap=200, strategy="structure", chapters=None):
    if strategy not in STRATEGIES or not 100 <= max_chars <= 8000 or not 0 <= overlap < max_chars // 2:
        raise ValueError("无效切分参数：长度 100–8000 字符，重叠小于一半")
    source = Path(source).resolve()
    text = source.read_text(encoding="utf-8-sig")
    line_starts = source_line_starts(text)
    sections, headings, fenced = {0, len(text)}, [], None
    for match in re.finditer(r"[^\n]*(?:\n|$)", text):
        line = match[0]
        marker = re.match(r"\s*(`{3,}|~{3,})", line)
        if marker:
            if fenced is None:
                fenced = marker[1][0]
            elif fenced == marker[1][0]:
                fenced = None
        elif fenced is None:
            heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
            if heading:
                sections.add(match.start())
                headings.append((match.start(), len(heading[1]), heading[2]))
    chapter_ranges = []
    for chapter in chapters or []:
        start = line_starts[chapter["start_line"] - 1]
        end = line_starts[chapter["end_line"]] if chapter["end_line"] < len(line_starts) else len(text)
        chapter_ranges.append((start, end, chapter["id"]))
    # All strategies respect the same externally supplied chapter boundaries.
    boundaries = {0, len(text)}
    for start, end, _ in chapter_ranges:
        boundaries.update((start, end))
    if strategy == "structure":
        boundaries.update(sections)
    boundaries = sorted(boundaries)
    results = []
    for region_start, region_end in zip(boundaries, boundaries[1:]):
        position = region_start
        while position < region_end:
            end = min(position + max_chars, region_end)
            if strategy != "fixed" and end < region_end:
                # Prefer paragraph, line, then sentence boundaries, with a minimum fill.
                prefix = text[position:end]
                for pattern in (r"\n\s*\n", r"\n", r"(?:[。！？]|[.!?][\s\n]+)"):
                    candidates = [m.end() for m in re.finditer(pattern, prefix) if m.end() >= max_chars // 2]
                    if candidates:
                        end = position + candidates[-1]
                        break
            start_trim = position
            while start_trim < end and text[start_trim].isspace():
                start_trim += 1
            end_trim = end
            while end_trim > start_trim and text[end_trim - 1].isspace():
                end_trim -= 1
            if start_trim < end_trim:
                path = []
                for offset, level, title in headings:
                    if offset > start_trim:
                        break
                    path = [(depth, name) for depth, name in path if depth < level] + [(level, title)]
                chapter_id = next((identity for a, b, identity in chapter_ranges if a <= start_trim < b), None)
                identity = hashlib.sha256(f"{source}:{strategy}:{max_chars}:{overlap}:{start_trim}:{end_trim}".encode()).hexdigest()[:20]
                results.append(dict(id=identity, source=str(source), title=" / ".join(name for _, name in path) or source.stem,
                                    start_line=bisect_right(line_starts, start_trim), end_line=bisect_right(line_starts, end_trim - 1),
                                    text=text[start_trim:end_trim], start_char=start_trim, end_char=end_trim,
                                    parent_start_char=region_start, parent_end_char=region_end, chapter_id=chapter_id))
            if end == region_end:
                break
            position = max(position + 1, end - overlap)
    return results
