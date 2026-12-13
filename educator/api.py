"""FastAPI HTTP interface for the local Easy-Reading workspace."""
import json
import os
import re
from io import BytesIO
from queue import SimpleQueue
from threading import Thread
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.routing import APIRoute
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.staticfiles import StaticFiles

from educator.atlas import draft_atlas_summary
from educator.book_import import BookImportError, MAX_FILE
from educator.chat import run_chat
from educator.conversations import ConversationError
from educator.reading_export import word_document
from educator.web import FRONTEND, ROOT, Workspace
from educator.weread import save_api_key, search_books


class RequestError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class JSONRoute(APIRoute):
    """Describe the existing JSON contract while enforcing body limits before parsing."""
    def __init__(self, *args, **kwargs):
        if "POST" in (kwargs.get("methods") or ()):
            kwargs["openapi_extra"] = {
                "requestBody": {"required": True, "content": {
                    "application/json": {"schema": {"type": "object"}}}},
            }
        super().__init__(*args, **kwargs)


async def read_payload(request: Request):
    host = request.url.netloc
    origin = request.headers.get("origin")
    local_hosts = request.app.state.local_hosts
    accepted_origins = {f"http://{allowed}" for allowed in local_hosts}
    accepted_origins.add(f"http://{host}")
    if origin and origin not in accepted_origins:
        raise RequestError("不允许跨来源操作", 403)
    settings = request.url.path.startswith(("/api/model/settings/", "/api/weread/"))
    if settings and (request.url.hostname not in ("127.0.0.1", "localhost")
                     or request.client is None or request.client.host not in ("127.0.0.1", "::1")):
        raise RequestError("配置仅可从本机预览访问。", 403)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise RequestError("请使用 JSON 请求", 415)

    limit = 4096 if request.url.path.startswith("/api/model/settings/") else (MAX_FILE + 2) // 3 * 4 + 1024 * 1024
    too_large = "模型配置过长。" if limit == 4096 else "请求大小超出限制"
    length = request.headers.get("content-length")
    if length is not None and (not length.isdecimal() or not 0 < int(length) <= limit):
        raise RequestError(too_large, 413)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise RequestError(too_large, 413)
        body.extend(chunk)
    if not body:
        raise RequestError(too_large, 413)
    payload = json.loads(body)
    if not isinstance(payload, dict):
        raise ValueError("无效请求")
    return payload


def conversation_events(store, identity, payload):
    events = SimpleQueue()

    def publish(kind, value):
        events.put(json.dumps({"type": kind, "value": value}, ensure_ascii=False) + "\n")

    def respond():
        try:
            result = store.send(identity, payload, progress=lambda step: publish("step", step))
            publish("result", result)
        except ConversationError as exc:
            publish("error", str(exc))
        except Exception:
            publish("error", "操作未完成，请重新打开会话查看。")
        finally:
            events.put(None)

    Thread(target=respond, daemon=True).start()
    for event in iter(events.get, None):
        yield event


def skill_archive():
    root = ROOT / ".agents" / "skills" / "book-study"
    archive = BytesIO()
    with ZipFile(archive, "w", ZIP_DEFLATED) as bundle:
        for name in ("SKILL.md", "references/reading-outputs.md", "references/learning-modes.md"):
            bundle.writestr(f"book-study/{name}", (root / name).read_bytes())
    return Response(archive.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="book-study.zip"'})


def create_app(workspace: Workspace | None = None, *, serve_static: bool = False,
               ui_origin: str | None = None) -> FastAPI:
    if workspace is None:
        workspace = Workspace(os.getenv("EDUCATOR_WORKSPACE") or None)
    ui = urlsplit(ui_origin or os.getenv("EDUCATOR_UI_ORIGIN", "http://127.0.0.1:8783"))
    app = FastAPI(title="Easy-Reading API", version="1.0", redoc_url=None)
    app.state.local_hosts = ({ui.netloc, f"127.0.0.1:{ui.port}", f"localhost:{ui.port}"}
                             if ui.scheme == "http" and ui.hostname in ("127.0.0.1", "localhost") and ui.port
                             else set())

    @app.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.url.path.startswith(("/api/", "/downloads/")):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(RequestError)
    @app.exception_handler(ConversationError)
    async def request_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=exc.status)

    @app.exception_handler(BookImportError)
    async def import_error(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(ValueError)
    @app.exception_handler(TypeError)
    @app.exception_handler(KeyError)
    @app.exception_handler(OSError)
    @app.exception_handler(RuntimeError)
    async def invalid_request(request, exc):
        message = ("书籍或章节不可用，请刷新后重试" if request.method == "GET"
                   else "操作未完成，请检查书籍、输入内容和本地模型配置")
        return JSONResponse({"error": message}, status_code=400)

    @app.get("/downloads/book-study.zip")
    def download_skill():
        return skill_archive()

    api = APIRouter(prefix="/api", route_class=JSONRoute)
    payload_input = Depends(read_payload)

    @api.get("/state")
    def state():
        return {"books": [workspace.public_book(book) for book in workspace.books()], "status": workspace.status()}

    @api.get("/books/{book_id}/chapters")
    def chapters(book_id: str):
        return workspace.chapters(workspace.book(book_id))

    @api.get("/books/{book_id}/chapters/{chapter_id}")
    def chapter(book_id: str, chapter_id: int):
        return workspace.chapter_content(book_id, chapter_id)

    @api.post("/books", status_code=201)
    def import_book(payload: dict = payload_input):
        return workspace.import_book(payload.get("filename"), payload.get("content"),
                                     payload.get("content_base64"), payload.get("generation_mode", "manual"))

    @api.get("/books/{book_id}/original.pdf")
    def original(request: Request, book_id: str):
        path = workspace.original_pdf_path(workspace.book(book_id))
        if path is None:
            raise RequestError("未保留原 PDF，请重新导入原文件。", 404)
        requested = request.headers.get("range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            size = path.stat().st_size
            first, last = match.groups() if match else ("", "")
            if first:
                valid = int(first) < size and (not last or int(first) <= int(last))
            else:
                valid = bool(last) and int(last) > 0 and size > 0
            if not valid:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        return FileResponse(path, media_type="application/pdf", filename="original.pdf",
                            content_disposition_type="inline", headers={"Cache-Control": "private, no-store"})

    @api.get("/books/{book_id}/pages/{page}.png")
    def original_page(book_id: str, page: int):
        return FileResponse(workspace.pdf_page_image(workspace.book(book_id), page), media_type="image/png")

    @api.get("/notes")
    def notes():
        return workspace.notes()

    @api.post("/notes", status_code=201)
    def save_note(payload: dict = payload_input):
        return workspace.save_note(payload)

    @api.get("/activity")
    def activity():
        return workspace.activity()

    @api.get("/books/{book_id}/reading-export")
    def export_index(book_id: str):
        return workspace.reading_exports(book_id)

    @api.post("/books/{book_id}/reading-export")
    def reading_export(book_id: str, payload: dict = payload_input):
        return workspace.reading_exports(book_id, payload.get("chapters"), payload.get("kinds"), include_content=True)

    @api.post("/reading-export/docx")
    def export_docx(payload: dict = payload_input):
        return Response(word_document(payload.get("markdown")),
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")

    @api.get("/conversations")
    def conversations(book_id: str = "", chapter_id: int | None = None):
        return workspace.conversations.list(book_id, chapter_id)

    @api.post("/conversations", status_code=201)
    def create_conversation(payload: dict = payload_input):
        return workspace.conversations.create(payload)

    @api.get("/conversations/{identity}")
    def conversation(identity: str):
        return workspace.conversations.get(identity)

    @api.post("/conversations/{identity}/settings")
    def conversation_settings(identity: str, payload: dict = payload_input):
        return workspace.conversations.settings(identity, payload)

    @api.post("/conversations/{identity}/send")
    def send(request: Request, identity: str, payload: dict = payload_input):
        if request.headers.get("accept") == "application/x-ndjson":
            return StreamingResponse(conversation_events(workspace.conversations, identity, payload),
                                     media_type="application/x-ndjson; charset=utf-8")
        return workspace.conversations.send(identity, payload)

    @api.post("/conversations/{identity}/delete")
    @api.post("/conversations/{identity}/restore")
    def delete_or_restore(request: Request, identity: str, payload: dict = payload_input):
        return workspace.conversations.delete(identity, restore=request.url.path.endswith("/restore"))

    @api.post("/pdf-uploads", status_code=201)
    def create_upload(payload: dict = payload_input):
        return workspace.import_jobs.create_upload(payload)

    @api.post("/import-jobs", status_code=202)
    def start_import(payload: dict = payload_input):
        return workspace.import_jobs.create(payload)

    @api.get("/import-jobs/{identity}")
    def import_status(identity: str):
        return workspace.import_jobs.get(identity)

    @api.get("/import-jobs/{identity}/pages/{page}.png")
    def import_page(identity: str, page: int):
        return FileResponse(workspace.import_jobs.page_image(identity, page), media_type="image/png")

    @api.post("/import-jobs/{identity}/upload")
    def upload_chunk(identity: str, payload: dict = payload_input):
        return workspace.import_jobs.upload_chunk(identity, payload)

    @api.post("/import-jobs/{identity}/finish-upload", status_code=202)
    def finish_upload(identity: str, payload: dict = payload_input):
        return workspace.import_jobs.finish_upload(identity)

    @api.post("/import-jobs/{identity}/cancel")
    @api.post("/import-jobs/{identity}/retry")
    @api.post("/import-jobs/{identity}/confirm")
    def import_action(request: Request, identity: str, payload: dict = payload_input):
        return workspace.import_jobs.action(identity, request.url.path.rsplit("/", 1)[-1], payload)

    @api.get("/books/{book_id}/outline")
    @api.get("/books/{book_id}/guide")
    def outline(request: Request, book_id: str):
        return workspace.book_outline(book_id, guide=request.url.path.endswith("/guide"))

    @api.post("/books/{book_id}/outline")
    @api.post("/books/{book_id}/guide")
    def build_outline(request: Request, book_id: str, payload: dict = payload_input):
        retry = payload.get("retry", False)
        if type(retry) is not bool:
            raise ValueError("invalid retry")
        return workspace.book_outline(book_id, generate=True, retry=retry, guide=request.url.path.endswith("/guide"))

    @api.post("/materials/brief")
    @api.post("/materials/lesson")
    def generate(request: Request, payload: dict = payload_input):
        retry = payload.get("retry", False)
        if type(retry) is not bool:
            raise ValueError("invalid retry")
        data = workspace.chapter_content(payload.get("book_id", ""), int(payload.get("chapter_id", 0)))
        store = workspace.lessons if request.url.path.endswith("/lesson") else workspace.briefs
        return store.generate(data["book"], data["chapter"], data["original"], retry)

    @api.get("/books/{book_id}/retrieval")
    def retrieval(book_id: str):
        return workspace.retrieval_status(book_id)

    @api.post("/retrieval/build", status_code=202)
    @api.post("/retrieval/cancel")
    def update_retrieval(request: Request, payload: dict = payload_input):
        return workspace.build_vectors(payload.get("book_id", ""), cancel=request.url.path.endswith("/cancel"))

    @api.post("/search")
    def search(payload: dict = payload_input):
        book = workspace.book(payload.get("book_id", ""))
        query = payload.get("query", "")
        if not isinstance(query, str):
            raise ValueError("invalid query")
        return {"evidence": workspace.retriever(book).search(query)}

    @api.post("/ask")
    def ask(payload: dict = payload_input):
        return workspace.ask(payload)

    @api.post("/chat")
    def chat(payload: dict = payload_input):
        return run_chat(payload.get("messages"), client=workspace.model_settings.client(),
                        context_manager=workspace.context_manager)

    @api.post("/learn")
    def learn(payload: dict = payload_input):
        return workspace.learn(payload)

    @api.get("/books/{book_id}/chapters/{chapter_id}/english")
    def english(book_id: str, chapter_id: int, edition: str | None = None):
        return workspace.english.get(workspace.chapter_content(book_id, chapter_id), selected=edition)

    @api.post("/books/{book_id}/chapters/{chapter_id}/english")
    def generate_english(book_id: str, chapter_id: int, payload: dict = payload_input):
        return workspace.english.get(workspace.chapter_content(book_id, chapter_id), generate=True)

    @api.get("/english/saves")
    def english_saves():
        return workspace.english.saved()

    @api.post("/english/saves", status_code=201)
    def save_english(payload: dict = payload_input):
        return workspace.english.save(payload)

    @api.post("/english/saves/remove")
    def remove_english(payload: dict = payload_input):
        return workspace.english.remove(payload.get("id"))

    @api.get("/english/dictionary")
    def dictionary(q: str = ""):
        return workspace.english.lookup(q)

    @api.get("/english/{edition_id}/{sentence_id}.wav")
    def audio(edition_id: str, sentence_id: str):
        edition = workspace.english.edition(edition_id)
        text = next((s["text"] for p in edition["paragraphs"] for s in p["sentences"] if s["id"] == sentence_id), None)
        if text is None:
            raise RequestError("句子不存在", 404)
        return Response(workspace.english_audio.clip(text), media_type="audio/wav",
                        headers={"Cache-Control": "private, max-age=86400"})

    @api.post("/model/settings/test")
    def test_model(payload: dict = payload_input):
        result, status = workspace.model_settings.test(payload)
        return JSONResponse(result, status_code=status)

    @api.post("/model/settings/save")
    def save_model(payload: dict = payload_input):
        result, status = workspace.model_settings.save(payload.get("token"))
        if status == 200:
            result["model_status"] = workspace.status()
        return JSONResponse(result, status_code=status)

    @api.post("/atlas/summary")
    def atlas_summary(payload: dict = payload_input):
        result, status = draft_atlas_summary(payload, workspace.model_client)
        return JSONResponse(result, status_code=status)

    @api.post("/weread/settings")
    def weread_settings(payload: dict = payload_input):
        save_api_key(workspace.root / "weread.key", payload.get("api_key"))
        return {"configured": True}

    @api.post("/weread/search")
    def weread_search(payload: dict = payload_input):
        return search_books(payload.get("query"), workspace.root / "weread.key")

    app.include_router(api)
    if serve_static:
        app.mount("/", StaticFiles(directory=FRONTEND, html=True))
    return app
