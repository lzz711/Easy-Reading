"""Optional cloud embeddings, persistent content cache and transparent hybrid retrieval."""
from array import array
import base64
from collections import Counter
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class RetrievalServiceError(RuntimeError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def load_settings():
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def post_json(url, key, payload, timeout=25):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RetrievalServiceError("检索服务地址无效，请检查本地配置。")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RetrievalServiceError("云端检索服务必须使用 HTTPS。")
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None
    request = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    started = time.perf_counter()
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            parts, size = [], 0
            while True:
                remaining = timeout - (time.perf_counter() - started)
                if remaining <= 0:
                    raise TimeoutError()
                sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
                if sock is not None:
                    sock.settimeout(remaining)
                chunk = response.read1(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > 16 * 1024 * 1024:
                    raise RetrievalServiceError("检索服务响应过大。")
                parts.append(chunk)
            raw = b"".join(parts)
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeError):
                raise RetrievalServiceError(f"检索服务未返回有效 JSON（响应 {len(raw)} 字节），完成的缓存保留。", retryable=True) from None
            if not isinstance(result, dict) or "error" in result or ("code" in result and "data" not in result and "output" not in result):
                raise RetrievalServiceError("检索服务返回异常，请检查本地配置。")
            return result
    except urllib.error.HTTPError as exc:
        status = exc.code
        exc.close()
        message = {401: "检索服务密钥或地域不匹配", 403: "检索模型尚未开通或无权限", 429: "检索服务限流"}.get(status, "检索服务调用失败")
        raise RetrievalServiceError(f"{message}（HTTP {status}）。") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise RetrievalServiceError("检索服务连接失败或超时，请稍后重试。", retryable=True) from None
    except (ValueError, TypeError):
        raise RetrievalServiceError("检索服务返回格式无效。") from None


class EmbeddingClient:
    def __init__(self):
        load_settings()
        self.key = os.getenv("EDUCATOR_EMBEDDING_API_KEY", "").strip()
        self.base_url = os.getenv("EDUCATOR_EMBEDDING_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
        self.model = os.getenv("EDUCATOR_EMBEDDING_MODEL", "text-embedding-v4")
        self.dimensions = int(os.getenv("EDUCATOR_EMBEDDING_DIMENSIONS", "1024"))
        self.timeout = float(os.getenv("EDUCATOR_RETRIEVAL_TIMEOUT", "25"))
        if not 1 <= self.dimensions <= 4096 or not 0 < self.timeout <= 120:
            raise RetrievalServiceError("向量维度或检索超时配置无效。")
        if not self.key:
            raise RetrievalServiceError("尚未配置向量模型，继续使用关键词检索。")
        self.namespace = hashlib.sha256(json.dumps([self.base_url, self.model, self.dimensions, "title-text-v1"]).encode()).hexdigest()

    def embed(self, texts):
        if not 1 <= len(texts) <= 10:
            raise RetrievalServiceError("向量化每批需要 1–10 条文本。")
        started = time.perf_counter()
        for attempt in range(2):
            remaining = self.timeout - (time.perf_counter() - started)
            if remaining <= 0:
                raise RetrievalServiceError("向量服务响应超时，完成的缓存保留。")
            try:
                data = post_json(self.base_url + "/embeddings", self.key,
                                 {"model": self.model, "input": texts, "dimensions": self.dimensions, "encoding_format": "base64"}, remaining)
                break
            except RetrievalServiceError as exc:
                if attempt or not exc.retryable:
                    raise
                time.sleep(min(.4, max(0, self.timeout - (time.perf_counter() - started))))
        rows = data.get("data", [])
        if not isinstance(rows, list) or len(rows) != len(texts) or any(not isinstance(row, dict) or type(row.get("index")) is not int for row in rows) or {row.get("index") for row in rows} != set(range(len(texts))):
            raise RetrievalServiceError("向量结果缺失或顺序标识无效，未写入缓存。")
        vectors = []
        for row in sorted(rows, key=lambda value: value["index"]):
            vector = row.get("embedding", [])
            if isinstance(vector, str):
                try:
                    values = array("f")
                    values.frombytes(base64.b64decode(vector, validate=True))
                    if sys.byteorder != 'little':
                        values.byteswap()
                    vector = values.tolist()
                except (ValueError, TypeError):
                    raise RetrievalServiceError("向量编码无效，未写入缓存。") from None
            if not isinstance(vector, list) or len(vector) != self.dimensions or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector):
                raise RetrievalServiceError("向量维度或数值无效，未写入缓存。")
            norm = math.hypot(*vector)
            if not norm or not math.isfinite(norm):
                raise RetrievalServiceError("向量结果为零，未写入缓存。")
            vectors.append([v / norm for v in vector])
        return vectors, data.get("usage", {})


class VectorCache:
    def __init__(self, path, client):
        self.path, self.client = Path(path), client
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.memory = {}
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS vectors(namespace TEXT, digest TEXT, vector BLOB, PRIMARY KEY(namespace,digest))")

    @staticmethod
    def text(chunk):
        return chunk.title + "\n" + chunk.text

    def get(self, text):
        digest = hashlib.sha256(text.encode()).hexdigest()
        if digest in self.memory:
            return self.memory[digest]
        with closing(sqlite3.connect(self.path, timeout=20)) as db:
            row = db.execute("SELECT vector FROM vectors WHERE namespace=? AND digest=?", (self.client.namespace, digest)).fetchone()
        if row is None:
            return None
        vector = array("f")
        vector.frombytes(row[0])
        if len(vector) != self.client.dimensions or not all(math.isfinite(v) for v in vector):
            raise RetrievalServiceError("本地向量缓存无效，请重新建立索引。")
        self.memory[digest] = vector
        return vector

    def ensure(self, texts, progress=None, cancel=None):
        usage, calls = {}, 0
        with self.lock:
            counts = Counter(texts)
            pending = [text for text in counts if self.get(text) is None]
            completed = len(texts) - sum(counts[text] for text in pending)
            if progress:
                progress(completed, len(texts))
            batches = iter([pending[offset:offset + 10] for offset in range(0, len(pending), 10)])
            workers = int(os.getenv("EDUCATOR_EMBEDDING_WORKERS", "4"))
            if not 1 <= workers <= 8:
                raise RetrievalServiceError("向量并发数应为 1–8。")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = []
                first_error = None
                def submit():
                    if cancel and cancel():
                        return
                    batch = next(batches, None)
                    if batch:
                        futures.append((batch, pool.submit(self.client.embed, batch)))
                for _ in range(workers):
                    submit()
                while futures:
                    batch, future = futures.pop(0)
                    try:
                        vectors, batch_usage = future.result()
                    except Exception as exc:
                        first_error = first_error or exc
                        continue
                    calls += 1
                    for name, value in batch_usage.items():
                        if type(value) in (int, float):
                            usage[name] = usage.get(name, 0) + value
                    with closing(sqlite3.connect(self.path, timeout=20)) as db, db:
                        db.executemany("INSERT OR REPLACE INTO vectors VALUES(?,?,?)", [
                            (self.client.namespace, hashlib.sha256(text.encode()).hexdigest(), array("f", vector).tobytes())
                            for text, vector in zip(batch, vectors)])
                    for text, vector in zip(batch, vectors):
                        self.memory[hashlib.sha256(text.encode()).hexdigest()] = array("f", vector)
                    completed += sum(counts[text] for text in batch)
                    if progress:
                        progress(completed, len(texts))
                    if first_error is None:
                        submit()
            if first_error is not None:
                raise first_error
            if cancel and cancel():
                raise RetrievalServiceError("已取消向量索引；完成的缓存保留，可继续建立。")
        return {"api_calls": calls, "usage": usage, "cached": len(texts), "model": self.client.model}


class Reranker:
    def __init__(self):
        load_settings()
        self.key = os.getenv("EDUCATOR_RERANK_API_KEY", "") or os.getenv("EDUCATOR_EMBEDDING_API_KEY", "")
        base = os.getenv("EDUCATOR_EMBEDDING_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
        parsed = urllib.parse.urlparse(base)
        self.url = os.getenv("EDUCATOR_RERANK_URL", "") or f"{parsed.scheme}://{parsed.netloc}/api/v1/services/rerank/text-rerank/text-rerank"
        self.model = os.getenv("EDUCATOR_RERANK_MODEL", "qwen3-rerank")
        if not self.key:
            raise RetrievalServiceError("排序模型尚未配置。")

    def rank(self, query, hits):
        data = post_json(self.url, self.key, {"model": self.model,
                         "input": {"query": query, "documents": [hit["title"] + "\n" + hit["text"] for hit in hits]},
                         "parameters": {"top_n": len(hits), "return_documents": False}})
        rows = data.get("output", {}).get("results", [])
        if not isinstance(rows, list) or len(rows) != len(hits) or any(not isinstance(row, dict) or type(row.get("index")) is not int for row in rows) or {row.get("index") for row in rows} != set(range(len(hits))):
            raise RetrievalServiceError("重排结果缺失，保留原检索排序。")
        if any(type(row.get("relevance_score")) not in (int, float) or not math.isfinite(row["relevance_score"]) for row in rows):
            raise RetrievalServiceError("重排分数无效，保留原检索排序。")
        rows.sort(key=lambda row: -row["relevance_score"])
        return [{**hits[row["index"]], "rerank_score": row["relevance_score"]} for row in rows], data.get("usage", {})


class HybridSearch:
    def __init__(self, base, cache=None, reranker=None):
        self.base, self.cache, self.reranker = base, cache, reranker
        self.diagnostics = {}

    def search(self, query, top_k=4, allowed_ids=None, mode="hybrid", expand=True, max_context_chars=8000,
               context_bounds=None):
        if mode not in {"bm25", "hybrid", "hybrid_rerank"} or not 1 <= top_k <= 100:
            raise ValueError("无效检索方式或数量")
        started = time.perf_counter()
        self.diagnostics = {"requested": mode, "actual": "bm25", "warnings": [], "usage": {}}
        lexical = self.base.search(query, 30, allowed_ids=allowed_ids)
        candidates = lexical
        if mode != "bm25":
            eligible = [chunk for chunk in self.base.chunks if allowed_ids is None or chunk.id in allowed_ids]
            try:
                if not eligible:
                    self.diagnostics.update(elapsed_ms=0, context_chars=0)
                    return []
                if self.cache is None:
                    raise RetrievalServiceError("向量模型尚未配置，使用关键词检索。")
                vectors = [(chunk, self.cache.get(self.cache.text(chunk))) for chunk in eligible]
                if any(vector is None for _, vector in vectors):
                    raise RetrievalServiceError("本章向量索引尚未就绪，使用关键词检索。")
                stats = self.cache.ensure([query])
                self.diagnostics["usage"]["embedding"] = stats
                q = self.cache.get(query)
                dense = sorted([(sum(a * b for a, b in zip(q, vector)), chunk) for chunk, vector in vectors], key=lambda pair: -pair[0])[:30]
                # Ranking score is not a confidence or answerability threshold.
                dense_hits = [{**asdict(chunk), "vector_score": round(score, 6)} for score, chunk in dense]
                scores, values = {}, {}
                for ranking in (lexical, dense_hits):
                    for rank, hit in enumerate(ranking, 1):
                        identity = hit["id"]
                        values[identity] = {**values.get(identity, {}), **hit}
                        scores[identity] = scores.get(identity, 0) + 1 / (60 + rank)
                candidates = [{**values[identity], "rrf_score": scores[identity]} for identity in sorted(scores, key=lambda item: (-scores[item], item))][:30]
                self.diagnostics["actual"] = "hybrid"
            except (RetrievalServiceError, ValueError, OSError):
                # Never pretend lexical results are semantic matches.
                self.diagnostics["warnings"].append("向量检索未就绪或调用失败，本次使用关键词检索。")
        if mode == "hybrid_rerank" and candidates:
            try:
                if self.reranker is None:
                    raise RetrievalServiceError("排序模型未就绪。")
                candidates, usage = self.reranker.rank(query, candidates)
                self.diagnostics["usage"]["rerank"] = usage
                self.diagnostics["actual"] += "_rerank"
            except (RetrievalServiceError, ValueError, OSError):
                self.diagnostics["warnings"].append("重排未完成，保留初步检索结果。")
        if context_bounds is not None:
            from educator.evidence_context import assemble_evidence
            selected, assembly = assemble_evidence(candidates, context_bounds, top_k, max_context_chars,
                                                    350 if expand else 0)
            self.diagnostics.update(assembly, elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            return [{**item, "retrieval_method": self.diagnostics["actual"]} for item in selected]
        selected, seen, used = [], set(), 0
        for hit in candidates:
            item = dict(hit)
            # Adjacent context remains inside the same source section/chapter.
            if expand and item.get("start_char") is not None:
                source = Path(item["source"]).read_text(encoding="utf-8-sig")
                left = max(item["parent_start_char"], item["start_char"] - 350)
                right = min(item["parent_end_char"], item["end_char"] + 350)
                # Only expand to full lines; don't introduce mid-word context fragments.
                newline = source.find("\n", left, item["start_char"])
                left = newline + 1 if newline >= 0 else item["start_char"]
                left = max(left, item["parent_start_char"])
                after = source.rfind("\n", item["end_char"], right)
                right = after if after >= item["end_char"] else item["end_char"]
                from educator.source_spans import line_starts, span_lines
                first_line, last_line = span_lines(line_starts(source), left, right)
                item.update(text=source[left:right], start_char=left, end_char=right,
                            start_line=first_line, end_line=last_line)
            span = (item["source"], item.get("start_char"), item.get("end_char"), item["text"])
            if span in seen or used + len(item["text"]) > max_context_chars:
                continue
            seen.add(span)
            used += len(item["text"])
            selected.append({**item, "retrieval_method": self.diagnostics["actual"]})
            if len(selected) == top_k:
                break
        self.diagnostics.update(elapsed_ms=round((time.perf_counter() - started) * 1000, 2), context_chars=used)
        return selected
