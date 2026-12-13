"""Local web workspace over real books, source retrieval and the existing tutor."""
import argparse
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
import uuid

from educator.models import ModelClient
from educator.model_settings import ModelSettings, PRESETS
from educator.briefs import Briefs
from educator.book_outline import BookOutlines
from educator.book_guide import BookGuides
from educator.lessons import Lessons
from educator.english_reader import EnglishReader
from educator.english_audio import EnglishAudio
from educator.book_import import BookImportError, convert_book, generation_mode, worker_command
from educator.learning import MODES, ACTIONS, progress, run_learning
from educator.ocr_import import ImportJobs
from educator.pipeline import run_question
from educator.chat import greeting_reply
from educator.context import ContextManager
from educator.conversations import Conversations
from educator.retrieval import Retriever, build_index, split_markdown, tokenize
from educator.vector_search import EmbeddingClient, VectorCache, HybridSearch, Reranker, RetrievalServiceError, load_settings
from educator.chunking import CHUNKING_VERSION
from pipeline_utils import atomic_text

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChapterRetriever:
    """Explicit chapter context fallback, not a claim of semantic query matching."""
    def __init__(self, base: Retriever, chapter: dict, hybrid=None, mode="bm25"):
        self.base = base
        self.chapter = chapter
        self.hybrid, self.mode = hybrid, mode
        self.diagnostics = {}

    def search(self, query: str, top_k: int = 4) -> list[dict]:
        start, end = self.chapter["start_line"], self.chapter["end_line"]
        eligible = [chunk for chunk in self.base.chunks if
                    (chunk.chapter_id == self.chapter["id"] if chunk.chapter_id is not None else chunk.start_line >= start and chunk.end_line <= end)]
        allowed = {chunk.id for chunk in eligible}
        bounds = None
        if self.hybrid and query:
            assembly = os.getenv("EDUCATOR_CONTEXT_ASSEMBLY", "chapter_v1")
            if assembly not in {"chapter_v1", "legacy"}:
                raise ValueError("无效证据组装方式")
            if (assembly == "chapter_v1" and
                    eligible and all(chunk.start_char is not None for chunk in eligible)):
                # The selected reading unit, not a PDF page heading, is the
                # hard boundary for neighboring evidence. Legacy indexes keep
                # their existing behavior because they have no exact offsets.
                bounds = {}
                for source in {chunk.source for chunk in eligible}:
                    lines = Path(source).read_text(encoding="utf-8-sig").splitlines(keepends=True)
                    bounds[source] = (sum(map(len, lines[:start - 1])), sum(map(len, lines[:end])))
            hits = self.hybrid.search(query, top_k, allowed_ids=allowed, mode=self.mode,
                                      context_bounds=bounds)
            self.diagnostics = self.hybrid.diagnostics
        else:
            hits = self.base.search(query, top_k, allowed_ids=allowed)
            self.diagnostics = {"requested": "bm25", "actual": "bm25", "warnings": []}
        if hits:
            return [{**hit, "retrieval_method": hit.get("retrieval_method", "chapter_bm25")} for hit in hits]
        self.diagnostics["context_fallback"] = True
        fallback = [{**asdict(chunk), "retrieval_method": "chapter_context", "score": None, "coverage": None} for chunk in eligible[:top_k]]
        if bounds is not None:
            from educator.evidence_context import assemble_evidence
            fallback, assembly = assemble_evidence(fallback, bounds, top_k, 8000, 0)
            self.diagnostics.update(assembly)
        self.diagnostics["context_chars"] = sum(len(item["text"]) for item in fallback)
        return fallback


class Workspace:
    def __init__(self, data_dir: Path | str | None = None):
        self.root = Path(data_dir or ROOT / ".educator" / "web").resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / "workspace.sqlite"
        self.lock = threading.RLock()
        self.learning_lock = threading.Lock()
        self.retrievers: dict[str, tuple[str, Retriever]] = {}
        load_settings()
        self.context_manager = ContextManager(self.root / "conversation-memory.sqlite")
        self.model_settings = ModelSettings(self.root / 'model-settings.json')
        self.briefs = Briefs(self.root / 'chapter-briefs.sqlite', self.model_client)
        self.lessons = Lessons(self.root / 'chapter-lessons.sqlite', self.model_client)
        self.outlines = BookOutlines(self.root / 'book-outlines.sqlite')
        self.guides = BookGuides(self.root / 'book-guides.sqlite')
        self.english = EnglishReader(self.root, self.model_client)
        self.english_audio = EnglishAudio(self.root)
        self.vector_caches = {}
        self.vector_jobs = {}
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY, title TEXT, source TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS book_imports(book_id TEXT PRIMARY KEY, info TEXT);
                CREATE TABLE IF NOT EXISTS notes(id TEXT PRIMARY KEY, book_id TEXT, chapter_id INTEGER,
                    title TEXT, body TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS activity(id TEXT PRIMARY KEY, kind TEXT, title TEXT,
                    book_id TEXT, detail TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS learning_sessions(id TEXT PRIMARY KEY, data TEXT, created_at TEXT);
                CREATE TABLE IF NOT EXISTS learning_requests(session_id TEXT, request_id TEXT, result TEXT,
                    PRIMARY KEY(session_id, request_id));
                CREATE TABLE IF NOT EXISTS learning_starts(request_id TEXT PRIMARY KEY, session_id TEXT);
            """)
        self.import_jobs = ImportJobs(self)
        self.conversations = Conversations(self)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def books(self) -> list[dict]:
        builtins = [
            {"id": "wealth", "title": "国富论", "english_title": "The Wealth of Nations", "author": "Adam Smith · 亚当·斯密", "source": str(ROOT / "examples/the-wealth-of-nations/the-wealth-of-nations.md"), "kind": "example", "color": "forest"},
            {"id": "economics", "title": "经济学概念学习", "english_title": "Economics, in practice", "author": "Educator · 原创开发素材", "source": str(ROOT / "examples/economics-demo.md"), "kind": "demo", "color": "clay"},
        ]
        with self.connect() as db:
            metadata = {row["book_id"]: json.loads(row["info"]) for row in db.execute("SELECT * FROM book_imports")}
            imported = [{**dict(row), "english_title": "Your personal library", "author": "本地导入", "kind": "imported", "color": "sage", "import_info": metadata.get(row["id"], {})} for row in db.execute("SELECT * FROM books ORDER BY created_at DESC")]
        return [{**book, "chapter_count": len(self.chapters(book)), "has_lessons": book["id"] == "wealth"} for book in builtins + imported]

    def book(self, book_id: str) -> dict:
        return next((book for book in self.books() if book["id"] == book_id), None) or self.not_found()

    @staticmethod
    def not_found():
        raise ValueError("没有找到这本书")

    def chapters(self, book: dict) -> list[dict]:
        source = Path(book["source"])
        page_lines = book.get("import_info", {}).get("page_lines")
        reading_units = book.get('import_info', {}).get('reading_units')
        if reading_units:
            return reading_units
        if page_lines:
            return [{"id": page["number"], "title": f'第 {page["number"]} 页', "short_title": f'第 {page["number"]} 页',
                     "start_line": page["start_line"], "end_line": page["end_line"]} for page in page_lines]
        lines = source.read_text(encoding="utf-8-sig").splitlines()
        progress = source.parent / "summaries/progress.json"
        if book["id"] == "wealth" and progress.is_file():
            entries = json.loads(progress.read_text(encoding="utf-8"))
            rows, previous = [], 0
            for key in sorted(entries, key=int):
                entry = entries[key]
                end = len(lines) if entry["next_offset"] == "END" else int(entry["next_offset"])
                rows.append({"id": int(key), "title": entry["title"], "short_title": re.sub(r"^.*?[：:]", "", entry["title"]),
                             "start_line": previous + 1, "end_line": end, "file_name": entry["file_name"]})
                previous = end
            return rows
        headings = []
        fenced = False
        for i, line in enumerate(lines):
            if re.match(r"^\s*(```|~~~)", line):
                fenced = not fenced
            if not fenced:
                match = re.match(r"^(#{1,3})\s+(.+)", line)
                if match:
                    headings.append((i, len(match[1]), match[2]))
        if headings:
            levels = sorted({level for _, level, _ in headings})
            depth = levels[1] if len(levels) > 1 and sum(level == levels[0] for _, level, _ in headings) == 1 else levels[0]
            headings = [(offset, level, title) for offset, level, title in headings if level == depth]
        if not headings:
            headings = [(0, 1, book["title"])]
        # Keep opening prose/title lines in the first reading unit. Adding a
        # synthetic chapter would shift IDs already used by notes and chats.
        return [{"id": i + 1, "title": title, "short_title": title, "start_line": 1 if i == 0 else offset + 1,
                 "end_line": headings[i + 1][0] if i + 1 < len(headings) else len(lines)} for i, (offset, _, title) in enumerate(headings)]

    def chapter(self, book: dict, chapter_id: int) -> dict:
        chapter = next((item for item in self.chapters(book) if item["id"] == chapter_id), None)
        if not chapter:
            raise ValueError("章节不存在")
        return chapter

    def retriever(self, book: dict) -> Retriever:
        strategy = os.getenv("EDUCATOR_CHUNK_STRATEGY", "structure")
        chunk_chars = int(os.getenv("EDUCATOR_CHUNK_CHARS", "1800"))
        overlap = int(os.getenv("EDUCATOR_CHUNK_OVERLAP", "200"))
        chapters = self.chapters(book)
        boundaries = hashlib.sha256(json.dumps(chapters, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        fingerprint = hashlib.sha256(Path(book["source"]).read_bytes()).hexdigest() + f":{CHUNKING_VERSION}:{strategy}:{chunk_chars}:{overlap}:{boundaries}"
        with self.lock:
            cached = self.retrievers.get(book["id"])
            if cached and cached[0] == fingerprint:
                return cached[1]
            destination = self.root / "indexes" / f"{book['id']}.json"
            build_index([book["source"]], destination, chunk_chars, strategy, overlap, chapters)
            retriever = Retriever(destination)
            self.retrievers[book["id"]] = fingerprint, retriever
            return retriever

    def vector_cache(self):
        client = EmbeddingClient()
        with self.lock:
            if client.namespace not in self.vector_caches:
                self.vector_caches[client.namespace] = VectorCache(self.root / "vectors.sqlite", client)
            return self.vector_caches[client.namespace]

    def retrieval_status(self, book_id):
        book = self.book(book_id)
        base = self.retriever(book)
        try:
            cache = self.vector_cache()
            ready = sum(cache.get(cache.text(chunk)) is not None for chunk in base.chunks)
            configured = True
        except (RetrievalServiceError, ValueError, OSError):
            ready, configured = 0, False
        with self.lock:
            job = dict(self.vector_jobs.get(book_id, {}))
        return {"book_id": book_id, "configured": configured, "ready": ready, "total": len(base.chunks),
                "strategy": base.chunking, "job": job,
                "context_assembly": os.getenv("EDUCATOR_CONTEXT_ASSEMBLY", "chapter_v1"),
                "mode": os.getenv("EDUCATOR_RETRIEVAL_MODE", "hybrid")}

    def build_vectors(self, book_id, cancel=False):
        book = self.book(book_id)
        with self.lock:
            previous = self.vector_jobs.get(book_id, {})
            if cancel:
                if previous.get("status") == "processing":
                    previous["cancel_requested"] = True
                return self.retrieval_status(book_id)
            if previous.get("status") == "processing":
                return self.retrieval_status(book_id)
            shared_cache, base = self.vector_cache(), self.retriever(book)
            # Build serialization must not block query embeddings for ready chapters.
            cache = VectorCache(shared_cache.path, shared_cache.client)
            cache.client = EmbeddingClient()
            cache.client.timeout = max(cache.client.timeout, 60)
            job = {"status": "processing", "completed": 0, "total": len(base.chunks), "cancel_requested": False}
            self.vector_jobs[book_id] = job
        def work():
            started = time.perf_counter()
            def update(completed, total):
                with self.lock:
                    job.update(completed=completed, total=total)
            try:
                stats = cache.ensure([cache.text(chunk) for chunk in base.chunks], update, lambda: job["cancel_requested"])
                with self.lock:
                    job.update(status="ready", stats=stats)
            except Exception as exc:
                with self.lock:
                    job.update(status="cancelled" if job["cancel_requested"] else "failed",
                               message=str(exc) if isinstance(exc, RetrievalServiceError) else "索引建立失败，完成的缓存保留。")
            finally:
                with self.lock:
                    job["elapsed_seconds"] = round(time.perf_counter() - started, 2)
        threading.Thread(target=work, daemon=True).start()
        return self.retrieval_status(book_id)

    def question_retriever(self, book, chapter, mode=None):
        mode = mode or os.getenv("EDUCATOR_RETRIEVAL_MODE", "hybrid")
        if mode not in {"bm25", "hybrid", "hybrid_rerank"}:
            raise ValueError("无效检索方式")
        try:
            cache = self.vector_cache() if mode != "bm25" else None
        except (RetrievalServiceError, ValueError, OSError):
            cache = None
        try:
            reranker = Reranker() if mode == "hybrid_rerank" else None
        except (RetrievalServiceError, ValueError):
            reranker = None
        base = self.retriever(book)
        return ChapterRetriever(base, chapter, HybridSearch(base, cache, reranker), mode)

    def model_client(self):
        return self.model_settings.client() or ModelClient()

    def status(self) -> dict:
        options = {"model_options": PRESETS}
        try:
            client = self.model_client()
            active = ({"service": client.service, "base_url": client.base_url, "json_mode": client.json_mode}
                      if client.service in PRESETS else None)
            return {**options, "model_configured": True, "provider": client.provider, "model": client.model,
                    "model_connection": active, "message": "问答将使用本地配置的模型"}
        except (ValueError, RuntimeError, OSError, TypeError, KeyError):
            return {**options, "model_configured": False, "message": "原文检索可用；配置模型后可启用 AI 讲解与核验"}

    def chapter_content(self, book_id: str, chapter_id: int) -> dict:
        book = self.book(book_id)
        chapter = self.chapter(book, chapter_id)
        lines = Path(book["source"]).read_text(encoding="utf-8-sig").splitlines()
        original = "\n".join(lines[chapter["start_line"] - 1:chapter["end_line"]])
        summary, lesson, keypoints = "", "", ""
        if book_id == "wealth":
            directory = Path(book["source"]).parent
            summary_path = directory / "summaries" / chapter["file_name"]
            lesson_path = directory / f"{chapter_id:02d}-{chapter['file_name']}"
            keypoint_path = directory / "keypoints" / chapter["file_name"]
            for kind, path in [("summary", summary_path), ("lesson", lesson_path), ("keypoints", keypoint_path)]:
                if path.is_file():
                    value = path.read_text(encoding="utf-8")
                    if kind == "summary": summary = value
                    elif kind == "lesson": lesson = value
                    else: keypoints = value
        evidence = self.chapter_evidence(book, chapter)
        overview = None
        if book_id == "wealth" and chapter_id == 2:
            # Human-authored reading guide; quotations are taken from the actual original.
            definitions = [
                ("熟练度的积累", "重复完成同一种任务，让技能在练习中逐渐精进。", "dexterity"),
                ("减少任务切换", "专注一道工序，节省在不同工作之间转换的时间。", "passing"),
                ("工具与机器的改进", "专门化的工作促使人们发明并使用更高效的工具。", "machines"),
            ]
            cards, excerpts = [], []
            for i, (title, text, keyword) in enumerate(definitions, 1):
                candidates = [(number + 1, line) for number, line in enumerate(lines) if chapter["start_line"] <= number + 1 <= chapter["end_line"] and keyword in line.lower()]
                if candidates:
                    preferred = {"dexterity": "first, the improvement", "passing": "secondly, the advantage", "machines": "thirdly, and lastly"}[keyword]
                    line_number, passage = next((candidate for candidate in candidates if candidate[1].lower().startswith(preferred)), candidates[0])
                    sentence = next((sentence.strip() for sentence in re.split(r"(?<=[.])\s+", passage) if keyword in sentence.lower()), passage)
                    evidence_id = f"wealth-line-{line_number}-{i}"
                    excerpts.append({"id": evidence_id, "source": book["source"], "title": title, "start_line": line_number,
                                     "end_line": line_number, "text": sentence, "retrieval_method": "reading_guide"})
                    cards.append({"title": title, "text": text, "evidence_id": evidence_id})
            overview = {"heading": "三种机制，一个核心思想。", "lead": "分工让反复的练习成为专长，也让协作创造更多可能。",
                        "cards": cards, "question": "如果市场规模很小，分工的优势还会一直存在吗？",
                        "english_title": "Division of Labor", "provenance": "本章导读 · 依据原文整理"}
            evidence = excerpts
        pdf_source = None
        if book.get('import_info', {}).get('format') == 'pdf':
            pdf_source = {'available': self.original_pdf_path(book) is not None,
                          'url': f'/api/books/{book_id}/original.pdf',
                          'pages': book['import_info'].get('pages', 0)}
        return {"book": self.public_book(book), "chapter": chapter, "original": original,
                "pdf_source": pdf_source,
                "brief": self.briefs.peek(book, chapter, original),
                "walkthrough": self.lessons.peek(book, chapter, original),
                "retrieval": self.retrieval_status(book_id),
                "summary": summary, "lesson": lesson, "keypoints": keypoints,
                "overview": overview, "evidence": evidence,
                "material_origin": "仓库已有教案 · 尚未经过当前核验 Agent 检查" if lesson else "当前章节原文"}

    def reading_exports(self, book_id, selected=None, kinds=("summary", "lesson"), *, include_content=False):
        """Read current saved editions without preparing indexes or calling a model."""
        book = self.book(book_id)
        lines = Path(book["source"]).read_text(encoding="utf-8-sig").splitlines()
        chapters = self.chapters(book)
        if selected is not None:
            chapter_ids = {chapter["id"] for chapter in chapters}
            if (not isinstance(selected, list) or not selected or
                    any(type(identity) is not int or identity not in chapter_ids for identity in selected)):
                raise ValueError("请选择本书的章节")
            selected = set(selected)
        if (not isinstance(kinds, (list, tuple)) or not kinds or
                any(kind not in ("summary", "lesson") for kind in kinds)):
            raise ValueError("请选择通览或精读")

        rows = []
        for chapter in chapters:
            if selected is not None and chapter["id"] not in selected:
                continue
            original = "\n".join(lines[chapter["start_line"] - 1:chapter["end_line"]])
            editions = {}
            for tab, store, field in (("summary", self.briefs, "brief"), ("lesson", self.lessons, "walkthrough")):
                if tab in kinds:
                    edition = store.peek(book, chapter, original)
                    if edition and edition["status"] == "ready":
                        editions[field] = edition
            row = {"chapter": {"id": chapter["id"], "short_title": chapter["short_title"]},
                   "available": sorted(editions)}
            if include_content:
                row.update(editions)
            rows.append(row)
        return {"book": {"title": book["title"]}, "chapters": rows}

    @staticmethod
    def public_book(book: dict) -> dict:
        return {key: value for key, value in book.items() if key != "source"}

    def book_outline(self, book_id, *, generate=False, retry=False, guide=False):
        book = self.book(book_id)
        chapters = self.chapters(book)
        text = Path(book['source']).read_text(encoding='utf-8-sig')
        store = self.guides if guide else self.outlines
        overview = store.get(book, chapters, text, self.briefs, generate=generate, retry=retry)
        return {'book': self.public_book(book), 'chapters': chapters, 'overview': overview}

    def chapter_evidence(self, book: dict, chapter: dict, limit: int = 4) -> list[dict]:
        return ChapterRetriever(self.retriever(book), chapter).search("", limit)

    def import_book(self, filename: str, content: str | None = None, content_base64: str | None = None,
                    mode: str = 'manual') -> dict:
        mode = generation_mode(mode)
        converted = convert_book(filename, content, content_base64)
        converted.info['generation_mode'] = mode
        original_pdf = None
        if converted.info.get('format') == 'pdf':
            import base64
            original_pdf = base64.b64decode(content_base64, validate=True)
        return self.save_converted_book(filename, converted, original_pdf=original_pdf)

    def save_converted_book(self, filename, converted, original_pdf=None) -> dict:
        content = converted.text
        book_id = uuid.uuid4().hex
        destination = self.root / "books" / f"{book_id}.md"
        atomic_text(destination, content)
        if original_pdf is not None:
            destination.with_suffix('.pdf').write_bytes(original_pdf)
        title_match = re.search(r"^#\s+(.+)$", content, re.M)
        title = (title_match[1] if title_match else Path(filename).stem)[:140]
        with self.connect() as db:
            db.execute("INSERT INTO books VALUES(?,?,?,?)", (book_id, title, str(destination), now()))
            db.execute("INSERT INTO book_imports VALUES(?,?)", (book_id, json.dumps(converted.info, ensure_ascii=False)))
        book = self.book(book_id)
        self.retriever(book)
        self.log("import", f"导入《{title}》", book_id)
        return self.public_book(book)

    def original_pdf_path(self, book):
        """Resolve only the selected book's retained original, never a client path."""
        info = book.get('import_info', {})
        if info.get('format') != 'pdf':
            return None
        if info.get('job_id'):
            try:
                path = self.import_jobs.folder(info['job_id']) / 'source.pdf'
                if path.is_file():
                    return path
            except (ValueError, OSError):
                pass
        path = self.root / 'books' / f"{book['id']}.pdf"
        return path if path.is_file() else None

    def pdf_page_image(self, book, number):
        info = book.get('import_info', {})
        if type(number) is not int or not 1 <= number <= min(info.get('pages', 0), 2000):
            raise BookImportError('PDF 页码不存在。')
        if info.get('job_id'):
            return self.import_jobs.page_image(info['job_id'], number)
        source = self.original_pdf_path(book)
        if source is None or not 1 <= number <= min(info.get('pages', 0), 2000):
            raise BookImportError('未保留原 PDF 或页码不存在，请重新导入原文件。')
        folder = self.root / 'pdf-previews' / book['id']
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'page-{number}.png'
        with self.import_jobs.preview_lock:
            if not path.is_file():
                try:
                    process = subprocess.run(worker_command('educator.ocr_import', [str(folder), '--preview', str(number), '--source', str(source)]),
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
                                             cwd=ROOT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                except subprocess.TimeoutExpired:
                    raise BookImportError('PDF 原页渲染超时，请重试。') from None
                if process.returncode or not path.is_file():
                    raise BookImportError('PDF 原页无法显示，请打开原 PDF 查看。')
        return path

    def log(self, kind: str, title: str, book_id: str, detail: str = "") -> None:
        with self.connect() as db:
            db.execute("INSERT INTO activity VALUES(?,?,?,?,?,?)", (uuid.uuid4().hex, kind, title[:240], book_id, detail[:500], now()))

    def activity(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM activity ORDER BY created_at DESC LIMIT 80")]

    def notes(self) -> list[dict]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM notes ORDER BY created_at DESC LIMIT 100")]

    def save_note(self, payload: dict) -> dict:
        book = self.book(payload.get("book_id", ""))
        chapter = self.chapter(book, int(payload.get("chapter_id", 0)))
        body = payload.get("body", "")
        if not isinstance(body, str) or not body.strip() or len(body) > 15000:
            raise ValueError("笔记内容需为 1 到 15000 字符")
        note = {"id": uuid.uuid4().hex, "book_id": book["id"], "chapter_id": chapter["id"],
                "title": chapter["short_title"], "body": body.strip(), "created_at": now()}
        with self.connect() as db:
            db.execute("INSERT INTO notes VALUES(:id,:book_id,:chapter_id,:title,:body,:created_at)", note)
        self.log("note", "保存笔记 · " + chapter["short_title"], book["id"])
        return note

    def ask(self, payload: dict, *, interactive=False, emit=None) -> dict:
        book = self.book(payload.get("book_id", ""))
        chapter = self.chapter(book, int(payload.get("chapter_id", 0)))
        question = payload.get("question", "")
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise ValueError("问题需为 1 到 2000 字符")
        mode = payload.get("mode", "verified")
        if mode not in {"rag", "verified"}:
            raise ValueError("不支持的问答模式")
        if interactive:
            greeting = greeting_reply(question)
            if greeting:
                return greeting
        configured = self.status()["model_configured"]
        dry_run = not configured or payload.get("retrieval_only") is True
        retriever = None

        def build_retriever():
            nonlocal retriever
            retriever = self.question_retriever(book, chapter, payload.get("retrieval_mode"))
            return retriever

        result = run_question(question, "", mode=mode, dry_run=dry_run,
                              client=None if dry_run else self.model_settings.client(), build_retriever=build_retriever,
                              history=payload.get("history"), context_manager=self.context_manager,
                              interactive=interactive,
                              chapter_context={"book": book["title"], "chapter": chapter["short_title"]}
                              if interactive else None,
                              load_contents=lambda: [item["short_title"] for item in self.chapters(book)[:100]],
                              emit=emit)
        if retriever is not None:
            result["retrieval"] = retriever.diagnostics
            result["retrieval_scope"] = "selected_chapter"
        if not configured:
            result["message"] = "已找到本章原文。配置模型后可获得 AI 讲解与核验。"
        self.log("search" if dry_run else "ask", question, book["id"], result["status"])
        return result

    def learning_evidence(self, book, chapter, query):
        """Line-addressed chapter samples, bounded to 12 chunks, never a semantic-match claim."""
        lines = Path(book["source"]).read_text(encoding="utf-8-sig").splitlines()
        chunks, buffer, start, end = [], [], chapter["start_line"], chapter["start_line"]

        def flush():
            if not buffer:
                return
            text = "\n".join(buffer).strip()
            if text:
                identity = hashlib.sha256(f'{book["source"]}:{start}:{end}:{text}'.encode()).hexdigest()[:20]
                chunks.append({"id": identity, "source": book["source"], "title": chapter["short_title"],
                               "start_line": start, "end_line": end, "text": text,
                               "retrieval_method": "chapter_context", "score": None, "coverage": None})
            buffer.clear()

        for number in range(chapter["start_line"], min(chapter["end_line"], len(lines)) + 1):
            line = lines[number - 1]
            for offset in range(0, max(1, len(line)), 1800):
                piece = line[offset:offset + 1800]
                if buffer and sum(len(part) + 1 for part in buffer) + len(piece) > 1800:
                    flush()
                if not buffer:
                    start = number
                end = number
                buffer.append(piece)
        flush()
        if len(chunks) <= 12:
            return chunks
        terms = set(tokenize(query))
        ranked = sorted(range(len(chunks)), key=lambda i: len(terms & set(tokenize(chunks[i]["text"]))), reverse=True)
        selected = set(ranked[:4])
        # Spread remaining context over the chapter; CJK queries may not match an English original.
        for count in (8, 12, 24):
            for i in range(count):
                selected.add(round(i * (len(chunks) - 1) / (count - 1)))
                if len(selected) == 12:
                    return [chunks[i] for i in sorted(selected)]
        return [chunks[i] for i in sorted(selected)][:12]

    def learn(self, payload: dict) -> dict:
        book = self.book(payload.get("book_id", ""))
        chapter = self.chapter(book, int(payload.get("chapter_id", 0)))
        mode, action = payload.get("mode"), payload.get("action", "respond")
        text, revision, request_id = payload.get("text", ""), payload.get("revision", 0), payload.get("request_id", "")
        if mode not in MODES or action not in ACTIONS:
            raise ValueError("不支持的学习模式或操作")
        if not isinstance(text, str) or len(text) > 2000 or (action == "respond" and not text.strip()):
            raise ValueError("请填写 1 到 2000 字符的主题或回答")
        if type(revision) is not int or revision < 0 or not isinstance(request_id, str) or not re.fullmatch(r"[a-zA-Z0-9-]{8,80}", request_id):
            raise ValueError("学习请求标识无效")
        identity = payload.get("session_id")
        if identity is not None and (not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{32}", identity)):
            raise ValueError("学习会话无效")
        if not self.learning_lock.acquire(blocking=False):
            raise ValueError("上一轮学习仍在处理中，请稍后重试")
        try:
            source_hash = hashlib.sha256(Path(book["source"]).read_bytes()).hexdigest()
            with self.connect() as db:
                if not identity:
                    existing = db.execute("SELECT session_id FROM learning_starts WHERE request_id=?", (request_id,)).fetchone()
                    if existing:
                        identity = existing["session_id"]
                if identity:
                    row = db.execute("SELECT data FROM learning_sessions WHERE id=?", (identity,)).fetchone()
                    if not row:
                        raise ValueError("学习会话不存在")
                    session = json.loads(row["data"])
                    if (session["book_id"], session["chapter_id"], session["mode"], session["source_hash"]) != (book["id"], chapter["id"], mode, source_hash):
                        raise ValueError("会话与当前章节、模式或原文版本不一致，请新开练习")
                    saved = db.execute("SELECT result FROM learning_requests WHERE session_id=? AND request_id=?", (identity, request_id)).fetchone()
                    if saved:
                        return json.loads(saved["result"])
                else:
                    if revision != 0 or action != "respond":
                        raise ValueError("请先提交主题或自己的理解")
                    identity = uuid.uuid4().hex
                    session = {"book_id": book["id"], "chapter_id": chapter["id"], "mode": mode,
                               "source_hash": source_hash, "revision": 0, "responses": 0,
                               "assistance": 0, "closed": False, "turns": []}
                    db.execute("INSERT INTO learning_sessions VALUES(?,?,?)", (identity, json.dumps(session, ensure_ascii=False), now()))
                    db.execute("INSERT INTO learning_starts VALUES(?,?)", (request_id, identity))
                if session["closed"] or revision != session["revision"]:
                    raise ValueError("练习已结束或进度已变化，请新开练习或使用当前进度")
                if action in {"hint", "explain"} and (not session["responses"] or session["assistance"] >= 3):
                    raise ValueError("本轮提示次数已用完，请作答或结束复盘")
                if action == "finish" and not session["responses"]:
                    raise ValueError("请先开始练习")
            evidence = self.learning_evidence(book, chapter, " ".join([turn["text"] for turn in session["turns"] if turn["action"] == "respond"] + [text]))
            if self.status()["model_configured"]:
                result = run_learning(session, action, text.strip(), evidence, client=self.model_settings.client())
            else:
                result = {"status": "model_error", "message": "尚未配置模型，交互练习没有开始。可以先阅读原文。",
                          "claims": [], "feedback": [], "question": "", "scenario": "", "follow_up": "",
                          "evidence": evidence, "model_calls": 0, "trace": [], "elapsed_seconds": 0}
            if result["status"] == "verified":
                session["revision"] += 1
                if action == "respond":
                    session["responses"] += 1
                    session["assistance"] = 0
                elif action in {"hint", "explain"}:
                    session["assistance"] += 1
                session["closed"] = result["finishing"]
                session["turns"].append({"action": action, "text": text.strip(),
                                         "reply": {key: result[key] for key in ["claims", "feedback", "question", "scenario"]}})
                if session["closed"]:
                    answers = [turn["text"] for turn in session["turns"] if turn["action"] == "respond"]
                    result["recap"] = {"initial": answers[0], "latest": answers[-1], "answers": len(answers),
                                       "early": action == "finish" and session["responses"] < 5}
            result.update(session_id=identity, progress=progress(session))
            with self.connect() as db:
                db.execute("UPDATE learning_sessions SET data=? WHERE id=?", (json.dumps(session, ensure_ascii=False), identity))
                if result["status"] == "verified":
                    db.execute("INSERT INTO learning_requests VALUES(?,?,?)", (identity, request_id, json.dumps(result, ensure_ascii=False)))
            self.log("learn", MODES[mode]["name"] + " · " + chapter["short_title"], book["id"], result["status"])
            return result
        finally:
            self.learning_lock.release()


def main():
    """Run the FastAPI service, with optional legacy static access for local scripts."""
    import uvicorn
    from educator.api import create_app

    parser = argparse.ArgumentParser(description="Easy-Reading 本地工作台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--workspace", help="本地工作区路径，也可以使用 EDUCATOR_WORKSPACE 环境变量")
    parser.add_argument("--api-only", action="store_true", help="由 Next.js 提供前端时只启动 API")
    args = parser.parse_args()
    workspace = Workspace(args.workspace or os.getenv("EDUCATOR_WORKSPACE") or None)
    uvicorn.run(create_app(workspace, serve_static=not args.api_only),
                host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
