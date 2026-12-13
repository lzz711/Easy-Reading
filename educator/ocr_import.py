"""Local, cancellable PDF OCR jobs with page review before indexing."""
import base64
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid

from educator.book_import import BookImportError, ImportedBook, MAX_FILE, MAX_TEXT, generation_mode, heading, worker_command
from educator.pdf_structure import (MAX_PDF_FILE, MAX_PDF_PAGES, UPLOAD_CHUNK,
                                    PDF_EXTRACTION_VERSION, extract_outline, infer_headings,
                                    outline_units, validate_units, reading_units)
from pipeline_utils import atomic_text

ROOT = Path(__file__).resolve().parents[1]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    body = json.dumps(value, ensure_ascii=False)
    # Windows readers (status polling, file scanners) can briefly deny rename.
    # Keep the atomic old-or-new file and retry; never write JSON in place.
    for attempt in range(7):
        try:
            atomic_text(path, body)
            return
        except PermissionError:
            if attempt == 6:
                raise
            time.sleep(.01 * 2 ** attempt)


class ImportJobs:
    def __init__(self, workspace):
        self.workspace = workspace
        self.root = workspace.root / "import-jobs"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.running = {}
        self.preview_lock = threading.Lock()
        for path in self.root.glob("*/job.json"):
            job = read_json(path)
            if job["status"] == "processing":
                job.update(status="failed", message="服务已重启，处理已中断。可继续处理，已完成页面和原文件仍在本地。")
                write_json(path, job)
            elif job['status'] == 'uploading' and (path.parent / 'source.pdf').is_file():
                # Recover a stop between renaming the fully uploaded file and
                # committing the processing status. Never request the bytes again.
                job.update(status='failed', message='上传文件已保存，服务重启后可继续处理。')
                write_json(path, job)

    def folder(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise BookImportError("导入任务不存在。")
        folder = self.root / identity
        if not (folder / "job.json").is_file():
            raise BookImportError("导入任务不存在。")
        return folder

    def get(self, identity):
        with self.lock:
            folder = self.folder(identity)
            job = read_json(folder / "job.json")
            public = {key: value for key, value in job.items() if key != "cancel_requested"}
            if job['status'] == 'uploading':
                partial = folder / 'upload.part'
                public['uploaded_bytes'] = partial.stat().st_size if partial.exists() else 0
            if job["status"] == "processing" and (folder / "progress.json").is_file():
                public.update(read_json(folder / "progress.json"))
            if job["status"] == "review":
                result = read_json(folder / 'result.json')
                public['pages'] = result['pages']
                public['outline'] = result.get('outline', [])
                public['outline_source'] = result.get('outline_source', 'none')
                public['reading_options'] = {name: outline_units(public['outline'], depth, len(public['pages']))
                                             for name, depth in [('chapters', 1), ('sections', 2)]}
                public['suggested_title'] = result.get('title', '')
            return public

    def create_upload(self, payload):
        filename, size, fingerprint = payload.get('filename'), payload.get('size'), payload.get('fingerprint')
        mode = generation_mode(payload.get('generation_mode', 'manual'))
        if not isinstance(filename, str) or not 0 < len(filename) <= 255 or not filename.lower().endswith('.pdf'):
            raise BookImportError('请选择有效的 PDF 文件。')
        if type(size) is not int or not 0 < size <= MAX_PDF_FILE:
            raise BookImportError('PDF 最大为 100 MB。')
        if not isinstance(fingerprint, str) or not re.fullmatch(r'[a-f0-9]{64}', fingerprint):
            raise BookImportError('上传文件标识无效，请重新选择文件。')
        with self.lock:
            if self.running:
                raise BookImportError('已有 PDF 正在处理，请先完成或取消当前任务。')
            identity = uuid.uuid4().hex
            folder = self.root / identity
            folder.mkdir()
            (folder / 'upload.part').touch()
            job = {'id': identity, 'filename': filename.replace('\\', '/').split('/')[-1],
                   'status': 'uploading', 'size': size, 'fingerprint': fingerprint, 'uploaded_bytes': 0,
                   'done': 0, 'total': 0, 'message': '请选择同一文件继续上传。', 'generation_mode': mode,
                   'generation': uuid.uuid4().hex, 'created_at': datetime.now(timezone.utc).isoformat(), 'force_ocr': False}
            write_json(folder / 'job.json', job)
        return self.get(identity)

    def upload_chunk(self, identity, payload):
        offset, encoded = payload.get('offset'), payload.get('content_base64')
        if type(offset) is not int or offset < 0 or not isinstance(encoded, str) or len(encoded) > (UPLOAD_CHUNK + 2) // 3 * 4:
            raise BookImportError('上传分片格式或大小无效。')
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise BookImportError('上传分片不完整，请重试。') from None
        if not data or len(data) > UPLOAD_CHUNK:
            raise BookImportError('每个上传分片需为 1 字节到 2 MB。')
        with self.lock:
            folder = self.folder(identity)
            job = read_json(folder / 'job.json')
            if job['status'] != 'uploading' or offset + len(data) > job['size']:
                raise BookImportError('当前任务不能继续上传，请重新选择文件。')
            partial = folder / 'upload.part'
            current = partial.stat().st_size
            if offset < current:
                with partial.open('rb') as stream:
                    stream.seek(offset)
                    if offset + len(data) > current or stream.read(len(data)) != data:
                        raise BookImportError('重传分片与已保存内容不一致。')
            elif offset == current:
                with partial.open('ab') as stream:
                    stream.write(data)
                    stream.flush()
            else:
                raise BookImportError('上传进度不一致，请重新选择同一文件以恢复。')
            job.update(uploaded_bytes=partial.stat().st_size, message='正在上传 PDF，已完成分片保存在本机。')
            write_json(folder / 'job.json', job)
        return self.get(identity)

    def finish_upload(self, identity):
        with self.lock:
            folder = self.folder(identity)
            job = read_json(folder / 'job.json')
            if job['status'] in {'processing', 'review', 'complete'}:
                return self.get(identity)
            partial = folder / 'upload.part'
            if job['status'] != 'uploading' or not partial.exists() or partial.stat().st_size != job['size']:
                raise BookImportError('PDF 尚未上传完整，请选择同一文件继续上传。')
            with partial.open('rb') as stream:
                if not stream.read(1024).lstrip().startswith(b'%PDF-'):
                    raise BookImportError('上传内容不是有效的 PDF。')
                stream.seek(0)
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if self.running:
                raise BookImportError('另一份 PDF 正在处理，请稍后继续。')
            partial.replace(folder / 'source.pdf')
            job.update(status='processing', source_sha256=digest, message='上传完成，正在按页提取文字…')
            write_json(folder / 'job.json', job)
            self._launch(identity)
        return self.get(identity)

    def create(self, payload):
        filename, encoded = payload.get("filename"), payload.get("content_base64")
        if not isinstance(filename, str) or not 0 < len(filename) <= 255 or not filename.lower().endswith(".pdf"):
            raise BookImportError("OCR 导入目前支持 PDF 文件。")
        if not isinstance(encoded, str) or len(encoded) > (MAX_FILE + 2) // 3 * 4:
            raise BookImportError("单本 PDF 最大 25 MB。")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise BookImportError("文件内容不完整，请重新选择 PDF。") from None
        if not data or len(data) > MAX_FILE or not data.lstrip().startswith(b"%PDF-"):
            raise BookImportError("请上传有效的 PDF 文件，单本最大 25 MB。")
        with self.lock:
            if self.running:
                raise BookImportError("已有 PDF 正在处理，请先完成或取消当前任务。")
            identity = uuid.uuid4().hex
            folder = self.root / identity
            folder.mkdir()
            (folder / "source.pdf").write_bytes(data)
            job = {"id": identity, "filename": filename.replace("\\", "/").split("/")[-1],
                   "status": "processing", "done": 0, "total": 0, "message": "正在读取 PDF…",
                   "generation": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat(), "force_ocr": False}
            write_json(folder / "job.json", job)
            self._launch(identity)
        return self.get(identity)

    def _launch(self, identity):
        event = threading.Event()
        self.running[identity] = event
        threading.Thread(target=self._run, args=(identity, event), daemon=True).start()

    def _run(self, identity, cancelled):
        folder = self.folder(identity)
        process = None
        status, message = "failed", "识别未完成，请重试。"
        try:
            command = worker_command("educator.ocr_import", [str(folder)])
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       cwd=ROOT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            started = time.monotonic()
            while process.poll() is None:
                if cancelled.wait(.2):
                    process.kill()
                    process.wait(timeout=10)
                    status, message = "cancelled", "已取消，未添加到书架。可重新开始。"
                    break
                if time.monotonic() - started > 3600:
                    process.kill()
                    process.wait(timeout=10)
                    message = "识别超过 60 分钟，请拆分 PDF 后重试。"
                    break
                progress_file = folder / "progress.json"
                if progress_file.exists() and time.time() - progress_file.stat().st_mtime > 180:
                    process.kill()
                    process.wait(timeout=10)
                    message = "单页处理或模型加载超过 3 分钟，请重试或拆分 PDF。"
                    break
            else:
                result = read_json(folder / "result.json") if (folder / "result.json").exists() else {}
                if process.returncode == 0 and "pages" in result:
                    status, message = "review", "文字已提取，请对照原页校对后加入书架。"
                else:
                    message = result.get("error", "PDF 处理失败，请检查文件或本地 OCR 依赖后重试。")
        except Exception:
            message = "PDF 处理失败，请检查本地 OCR 依赖后重试。"
        finally:
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
            with self.lock:
                job = read_json(folder / "job.json")
                if cancelled.is_set():
                    status, message = "cancelled", "已取消，未添加到书架。可重新开始。"
                job.update(status=status, message=message)
                if status == 'review':
                    completed = read_json(folder / 'result.json')
                    job.update(done=len(completed['pages']), total=len(completed['pages']),
                               reused_pages=completed.get('reused_pages', 0))
                write_json(folder / "job.json", job)
                self.running.pop(identity, None)

    def action(self, identity, action, payload):
        with self.lock:
            folder = self.folder(identity)
            job = read_json(folder / "job.json")
            if action == "cancel":
                if job["status"] == "complete":
                    raise BookImportError("书籍已加入书架。")
                if identity in self.running:
                    self.running[identity].set()
                    job["message"] = "正在取消…"
                else:
                    job.update(status="cancelled", message="已取消，未添加到书架。可重新开始。")
                write_json(folder / "job.json", job)
            elif action == "retry":
                if job["status"] not in {"failed", "cancelled", "review"} or self.running:
                    raise BookImportError("请等待当前任务结束后重试。")
                if type(payload.get("force_ocr", False)) is not bool:
                    raise BookImportError("识别选项无效。")
                if not (folder / 'source.pdf').is_file():
                    job.update(status='uploading', message='请选择同一文件继续上传。')
                    write_json(folder / 'job.json', job)
                    return self.get(identity)
                force = payload.get('force_ocr', False)
                job.update(status="processing", message="正在继续处理，已完成页面将复用…",
                           generation=uuid.uuid4().hex if force else job['generation'],
                           force_ocr=force or job.get('force_ocr', False))
                write_json(folder / "job.json", job)
                write_json(folder / "progress.json", {"done": 0, "total": 0, "message": "正在准备识别…"})
                self._launch(identity)
            elif action == "confirm":
                if job["status"] == "complete":
                    return {**self.get(identity), "book": self.workspace.public_book(self.workspace.book(job["book_id"]))}
                if job["status"] != "review":
                    raise BookImportError("请等待识别完成后再确认。")
                result = read_json(folder / "result.json")
                pages = result["pages"]
                units = payload.get('reading_units')
                if units is not None:
                    units = validate_units(units, len(pages))
                edits = payload.get("pages")
                if not isinstance(edits, list) or len(edits) != len(pages) or any(not isinstance(text, str) for text in edits):
                    raise BookImportError("校对内容不完整，请刷新预览后重试。")
                if not any(text.strip() for text in edits) or sum(len(text.encode("utf-8")) for text in edits) > MAX_TEXT - 20000:
                    raise BookImportError("请填写正文文字，校对后的全文不能超过 6 MB。")
                title = payload.get('title', '')
                if not isinstance(title, str) or len(title) > 140:
                    raise BookImportError('书名最多为 140 个字符。')
                title = heading(title) or heading(result.get('title', '')) or heading(Path(job['filename']).stem)
                text = '# ' + title + '\n\n'
                parts = [text]
                ranges, edited = [], []
                line_count = len(text.splitlines())
                for page, value in zip(pages, edits):
                    start = line_count + 1
                    part = f'## 第 {page["number"]} 页\n\n' + (value.strip() or "（此页未提取到文字，已保留页码。）") + "\n\n"
                    parts.append(part)
                    line_count += len(part.splitlines())
                    ranges.append({"number": page["number"], "start_line": start, "end_line": line_count})
                    if value != page["text"]:
                        edited.append(page["number"])
                text = ''.join(parts)
                mode = generation_mode(payload.get('generation_mode', job.get('generation_mode', 'manual')))
                info = {"format": "pdf", "filename": job["filename"], "job_id": identity, "pages": len(pages),
                        "generation_mode": mode,
                        "page_lines": ranges, "ocr_pages": [p["number"] for p in pages if p["method"] == "ocr"],
                        'ocr_inference_pages': [p['number'] for p in pages if p.get('ocr_inference', p.get('lines', 0) > 0)],
                        "edited_pages": edited, "review_confirmed": True, "ocr_engine": result.get("ocr_engine"),
                        "notice": "PDF 文字已提取并确认导入；含 OCR 的页面可能有识别误差，可在原文对照中查看扫描原页。",
                        "warnings": result.get("warnings", [])}
                if units is not None:
                    info.update(reading_units=reading_units(units, ranges, text.splitlines()), reading_mode='outline',
                                outline_source=result.get('outline_source', 'manual'))
                else:
                    info['reading_mode'] = 'pages'
                book = self.workspace.save_converted_book(job["filename"], ImportedBook(text, info))
                job.update(status="complete", message="已加入书架。", book_id=book["id"])
                write_json(folder / "job.json", job)
                return {**self.get(identity), "book": book}
            else:
                raise BookImportError("不支持的导入操作。")
        return self.get(identity)

    def page_image(self, identity, number):
        folder = self.folder(identity)
        if type(number) is not int or not 1 <= number <= MAX_PDF_PAGES:
            raise BookImportError("页面不存在。")
        path = folder / f"page-{number}.png"
        if not path.is_file():
            with self.preview_lock:
                if not path.is_file():
                    try:
                        process = subprocess.run(worker_command('educator.ocr_import', [str(folder), '--preview', str(number)]),
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
                                                 cwd=ROOT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    except subprocess.TimeoutExpired:
                        raise BookImportError('原页预览生成超时，请稍后重试。') from None
                    if process.returncode or not path.is_file():
                        raise BookImportError('页面不存在或预览生成失败。')
        return path


def render_page(document, index, folder):
    page = document[index]
    try:
        width, height = page.get_size()
        if width <= 0 or height <= 0:
            raise BookImportError('PDF 页面尺寸无效。')
        bitmap = page.render(scale=min(2.5, 2200 / max(width, height)))
        try:
            image = bitmap.to_pil().convert('RGB')
            temporary = folder / f'page-{index + 1}.tmp'
            image.save(temporary, format='PNG')
            temporary.replace(folder / f'page-{index + 1}.png')
            return image
        finally:
            bitmap.close()
    finally:
        page.close()


def preview_page(folder, number, source=None):
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(source or folder / 'source.pdf')
    try:
        if not 1 <= number <= min(len(document), MAX_PDF_PAGES):
            raise BookImportError('页面不存在。')
        image = render_page(document, number - 1, folder)
        image.close()
    finally:
        document.close()


def recognize_document(folder):
    """Runs in one isolated process; PDFium is never called concurrently in threads."""
    from pypdf import PdfReader
    try:
        import pypdfium2 as pdfium
    except ImportError:
        raise BookImportError("缺少 PDF 预览组件，请安装 requirements-ocr.txt 后重试。") from None
    job = read_json(folder / "job.json")
    reader = PdfReader(folder / "source.pdf")
    if reader.is_encrypted:
        raise BookImportError("PDF 已加密，请先在本地解密并另存。")
    total = len(reader.pages)
    if not 1 <= total <= MAX_PDF_PAGES:
        raise BookImportError(f'PDF 需为 1 到 {MAX_PDF_PAGES} 页，请拆分后导入。')
    with (folder / 'source.pdf').open('rb') as source:
        source_hash = hashlib.file_digest(source, 'sha256').hexdigest()
    outline = extract_outline(reader)
    checkpoint_dir = folder / 'page-text'
    checkpoint_dir.mkdir(exist_ok=True)
    pages, engine, size, reused = [], None, 0, 0
    document = pdfium.PdfDocument(folder / "source.pdf")
    try:
        for index, native in enumerate(reader.pages):
            number = index + 1
            checkpoint = checkpoint_dir / f'{number}.json'
            cached = None
            try:
                saved = read_json(checkpoint)
                candidate = saved.get('page', {})
                if (saved.get('version') == PDF_EXTRACTION_VERSION and saved.get('source_sha256') == source_hash
                        and saved.get('generation') == job['generation'] and candidate.get('number') == number
                        and isinstance(candidate.get('text'), str) and candidate.get('method') in {'text', 'ocr'}
                        and type(candidate.get('low_confidence_lines')) is int and type(candidate.get('lines')) is int):
                    cached = candidate
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            if cached is not None:
                size += len(cached['text'].encode('utf-8'))
                if size > MAX_TEXT - 20000:
                    raise BookImportError('提取文字超过 6 MB，请拆分后导入。')
                pages.append(cached)
                reused += 1
                write_json(folder / 'progress.json', {'done': number, 'total': total, 'reused_pages': reused,
                           'message': f'已恢复 {reused} 个已完成页面 · {number} / {total} 页'})
                continue
            write_json(folder / "progress.json", {"done": index, "total": total, "message": f"正在读取第 {number} / {total} 页…"})
            stream = native.get_contents()
            if stream is not None and len(stream.get_data()) > 8 * 1024 * 1024:
                raise BookImportError("PDF 单页内容过于复杂，请拆分后重试。")
            text = (native.extract_text() or "").strip()
            method, low, lines, inference = "text", 0, 0, False
            if not text or job.get("force_ocr"):
                image = render_page(document, index, folder)
                method = "ocr"
                # White/solid blank pages need no inference and are never hallucinated into text.
                import numpy as np
                pixels = np.asarray(image)
                if float(pixels.std()) < 1.0:
                    text = ""
                else:
                    if engine is None:
                        write_json(folder / "progress.json", {"done": index, "total": total, "message": "正在加载本地 OCR 模型…"})
                        try:
                            import rapidocr
                            from rapidocr import RapidOCR
                            models = Path(rapidocr.__file__).parent / "models"
                            paths = {"Det.model_path": models / "PP-OCRv6_det_small.onnx",
                                     "Cls.model_path": models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
                                     "Rec.model_path": models / "PP-OCRv6_rec_small.onnx"}
                            if not all(path.is_file() and path.stat().st_size for path in paths.values()):
                                raise RuntimeError("Bundled OCR models are missing")
                            engine = RapidOCR(params={**{key: str(path) for key, path in paths.items()},
                                                      "Global.log_level": "warning",
                                                      "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                                                      "EngineConfig.onnxruntime.inter_op_num_threads": 1})
                        except Exception:
                            raise BookImportError("OCR 模型加载失败，请重新安装 requirements-ocr.txt 后重试。") from None
                    write_json(folder / "progress.json", {"done": index, "total": total, "message": f"正在 OCR 识别第 {number} / {total} 页…"})
                    try:
                        result = engine(image)
                        inference = True
                        texts = list(result.txts) if result.txts is not None else []
                        scores = list(result.scores) if result.scores is not None else []
                        text = "\n".join(texts)
                        lines = len(texts)
                        low = sum(float(score) < .8 for score in scores)
                    except Exception:
                        raise BookImportError(f"第 {number} 页 OCR 识别失败，可重试或拆分文件。") from None
                image.close()
            size += len(text.encode("utf-8"))
            if size > MAX_TEXT - 20000:
                raise BookImportError("提取文字超过 6 MB，请拆分后导入。")
            value = {"number": number, "text": text, "method": method, "low_confidence_lines": low, "lines": lines, 'ocr_inference': inference}
            write_json(checkpoint, {'version': PDF_EXTRACTION_VERSION, 'generation': job['generation'],
                                   'source_sha256': source_hash, 'page': value})
            pages.append(value)
            write_json(folder / "progress.json", {"done": number, "total": total, 'reused_pages': reused,
                       "message": f"已完成 {number} / {total} 页"})
    finally:
        document.close()
    empty = sum(not page["text"] for page in pages)
    low_pages = sum(bool(page["low_confidence_lines"]) for page in pages)
    warnings = []
    if empty:
        warnings.append(f"初次识别有 {empty} 页没有提取到文字，已保留原页供核对。")
    if low_pages:
        warnings.append(f"初次 OCR 有 {low_pages} 页包含低置信度文字，可在原文对照中复查。")
    if not outline:
        outline = infer_headings(pages)
        outline_source = 'text_headings' if outline else 'none'
    else:
        outline_source = 'pdf_bookmarks'
    title = heading(str(reader.metadata.title or '')) if reader.metadata else ''
    return {"pages": pages, "warnings": warnings, 'outline': outline, 'outline_source': outline_source,
            'title': title, 'source_sha256': source_hash, 'reused_pages': reused,
            "ocr_engine": "RapidOCR 3.10 / ONNX Runtime CPU" if any(page.get('ocr_inference', page.get('lines', 0) > 0) for page in pages) else None}


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    if '--preview' in sys.argv:
        try:
            number = int(sys.argv[sys.argv.index('--preview') + 1])
            source = Path(sys.argv[sys.argv.index('--source') + 1]) if '--source' in sys.argv else None
            preview_page(directory, number, source)
        except Exception:
            sys.exit(1)
        sys.exit(0)
    try:
        write_json(directory / "result.json", recognize_document(directory))
    except BookImportError as exc:
        write_json(directory / "result.json", {"error": str(exc)})
        sys.exit(1)
    except Exception as exc:
        write_json(directory / "result.json", {"error": "PDF 处理失败，请检查文件是否损坏或缺少本地依赖。", "error_kind": type(exc).__name__})
        sys.exit(1)
