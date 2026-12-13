"""Local, source-addressable BM25 retrieval. No model or API required."""
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import re

from pipeline_utils import atomic_text

INDEX_VERSION = 1


def tokenize(text: str) -> list[str]:
    terms = re.findall(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text.lower())
    for sequence in re.findall(r"[\u3400-\u9fff]+", text):
        terms.extend(sequence[i:i + 2] for i in range(len(sequence) - 1))
        if len(sequence) == 1:
            terms.append(sequence)
    return terms


@dataclass(frozen=True)
class Chunk:
    id: str
    source: str
    title: str
    start_line: int
    end_line: int
    text: str
    start_char: int | None = None
    end_char: int | None = None
    parent_start_char: int | None = None
    parent_end_char: int | None = None
    chapter_id: int | None = None


def split_markdown(source: Path, max_chars: int = 1800) -> list[Chunk]:
    if max_chars < 100:
        raise ValueError("分块长度至少为 100 字符")
    lines = source.read_text(encoding="utf-8-sig").splitlines()
    chunks: list[Chunk] = []
    headings: list[tuple[int, str]] = []
    buffer: list[str] = []
    start, end, size = 1, 1, 0
    fenced = False
    fence_marker = ""

    def flush() -> None:
        nonlocal buffer, size
        body = "\n".join(buffer).strip()
        if body:
            identity = f"{source.resolve()}:{start}:{end}:{len(chunks)}:{body}"
            chunk_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
            title = " / ".join(item[1] for item in headings) or source.stem
            chunks.append(Chunk(chunk_id, str(source.resolve()), title, start, end, body))
        buffer, size = [], 0

    for number, line in enumerate(lines, 1):
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line) if not fenced else None
        if heading:
            flush()
            level = len(heading[1])
            headings = [(depth, name) for depth, name in headings if depth < level]
            headings.append((level, heading[2]))
        if marker:
            if not fenced:
                fenced, fence_marker = True, marker[1][0]
            elif marker[1][0] == fence_marker:
                fenced = False
        pieces = [line[offset:offset + max_chars] for offset in range(0, max(1, len(line)), max_chars)]
        for piece in pieces:
            if buffer and size + len(piece) + 1 > max_chars:
                flush()
            if not buffer:
                start = number
            end = number
            buffer.append(piece)
            size += len(piece) + 1
    flush()
    return chunks


def build_index(paths: list[str | Path], destination: str | Path, max_chars: int = 1800,
                strategy: str = "legacy", overlap: int = 200, chapters=None) -> dict:
    resolved = sorted({Path(path).resolve() for path in paths}, key=str)
    if not resolved:
        raise ValueError("至少选择一本 Markdown 原书")
    documents, chunks = [], []
    for source in resolved:
        if source.suffix.lower() != ".md" or not source.is_file():
            raise ValueError(f"输入必须是已存在的 Markdown 文件: {source}")
        if strategy == "legacy":
            book_chunks = split_markdown(source, max_chars)
        else:
            from educator.chunking import chunk_source
            book_chunks = [Chunk(**item) for item in chunk_source(source, max_chars, overlap, strategy, chapters)]
        if not book_chunks:
            raise ValueError(f"原书没有可索引内容: {source}")
        documents.append({"source": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
        chunks.extend(asdict(chunk) for chunk in book_chunks)
    from educator.chunking import CHUNKING_VERSION
    index = {"version": INDEX_VERSION, "retriever": "bm25-cjk-bigram", "documents": documents, "chunks": chunks,
             "chunking": {"version": CHUNKING_VERSION, "strategy": strategy, "max_chars": max_chars, "overlap": overlap if strategy != "legacy" else 0}}
    atomic_text(destination, json.dumps(index, ensure_ascii=False, indent=2))
    return {"documents": len(documents), "chunks": len(chunks), "index": str(Path(destination).resolve())}


class Retriever:
    def __init__(self, path: str | Path, *, tokenizer=tokenize):
        index = json.loads(Path(path).read_text(encoding="utf-8"))
        if index.get("version") != INDEX_VERSION:
            raise ValueError("索引版本不兼容，请重新 index")
        for document in index["documents"]:
            source = Path(document["source"])
            if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != document["sha256"]:
                raise ValueError("原文已修改或移动，请重新建立索引后再引用")
        self.documents = index["documents"]
        self.chunking = index.get("chunking", {"strategy": "legacy"})
        self.chunks = [Chunk(**chunk) for chunk in index["chunks"]]
        self.by_id = {chunk.id: chunk for chunk in self.chunks}
        self.tokenizer = tokenizer
        self.term_counts = [Counter(self.tokenizer(chunk.title + "\n" + chunk.text)) for chunk in self.chunks]
        self.lengths = [sum(counts.values()) for counts in self.term_counts]
        self.average_length = sum(self.lengths) / max(1, len(self.lengths))
        self.document_frequency: Counter = Counter()
        for counts in self.term_counts:
            self.document_frequency.update(counts.keys())

    def search(self, query: str, top_k: int = 4, min_coverage: float = 0.2, allowed_ids=None) -> list[dict]:
        if not 1 <= top_k <= 100:
            raise ValueError("top_k 必须在 1 到 100 之间")
        if not 0 <= min_coverage <= 1:
            raise ValueError("min_coverage 必须在 0 到 1 之间")
        if len(query) > 2000:
            raise ValueError("检索问题最长 2000 字符")
        terms = set(self.tokenizer(query))
        if not terms:
            return []
        scores = []
        n = len(self.chunks)
        for i, counts in enumerate(self.term_counts):
            if allowed_ids is not None and self.chunks[i].id not in allowed_ids:
                continue
            matched = terms & counts.keys()
            coverage = len(matched) / len(terms)
            if not matched or coverage < min_coverage:
                continue
            score = 0.0
            for term in matched:
                frequency = counts[term]
                df = self.document_frequency[term]
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                normalization = 1.2 * (0.25 + 0.75 * self.lengths[i] / max(1, self.average_length))
                score += idf * frequency * 2.2 / (frequency + normalization)
            scores.append((score, i, coverage))
        scores.sort(key=lambda item: (-item[0], self.chunks[item[1]].id))
        return [{**asdict(self.chunks[i]), "score": round(score, 6), "coverage": round(coverage, 4)} for score, i, coverage in scores[:top_k]]

    def get_chunk(self, chunk_id: str) -> dict:
        if chunk_id not in self.by_id:
            raise ValueError("证据 ID 不在当前索引中")
        return asdict(self.by_id[chunk_id])
