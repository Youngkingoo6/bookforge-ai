"""Loopback workbench API for uploading, reviewing and publishing a PDF."""

import asyncio
from contextlib import asynccontextmanager, suppress
import json
import logging
import os
from pathlib import Path
import re
import shutil
from threading import Lock
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import pymupdf as pdf
from sqlalchemy import select, text
from starlette.middleware.trustedhost import TrustedHostMiddleware

from bookforge.convert import read_revision
from bookforge.extract import digest_file, inspect_pdf

from .storage import DATA, EPUBCHECK, Job, Session, initialize
from .worker import dispatch, schedule

UPLOAD_LIMIT = 128 * 1024 * 1024
PDF_LOCK = Lock()
LOGGER = logging.getLogger(__name__)
REVISION = r"[0-9a-f]{64}"
ACCEPTED_ASSET = re.compile(rf"{REVISION}\.(png|jpg|svg)")


def _mineru_available():
    executable = os.getenv("BOOKFORGE_MINERU_BIN")
    models = Path(os.environ.get("MINERU_HOME", Path.home() / ".cache" / "mineru"))
    return bool(executable and os.access(executable, os.X_OK)
                and (models / "models/MinerU-4_models_onnx/.mineru_files.json").is_file())


async def reconcile():
    while True:
        try:
            await asyncio.to_thread(dispatch)
        except Exception:
            LOGGER.exception("BookForge dispatch failed")
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(app):
    initialize()
    scheduler = asyncio.create_task(reconcile())
    try:
        yield
    finally:
        scheduler.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler


app = FastAPI(title="BookForge AI", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware,
                   allowed_hosts=os.getenv("BOOKFORGE_HOSTS", "localhost,127.0.0.1,testserver").split(","))


@app.middleware("http")
async def local_browser_requests(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        if request.headers.get("x-bookforge-client") != "local" or (
            origin and urlsplit(origin).netloc != request.headers.get("host")
        ):
            return JSONResponse({"detail": "此操作需要从 BookForge 本地工作台发起。"}, 403)
    if request.method == "POST":
        length = request.headers.get("content-length")
        if length and (not length.isdigit() or int(length) > 2 * UPLOAD_LIMIT + 65536):
            return JSONResponse({"detail": "上传文件过大。"}, 413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _job(session, identifier, *, lock=False):
    row = session.get(Job, str(identifier), with_for_update=lock)
    if row is None:
        raise HTTPException(404, "作业不存在")
    return row


def _view(job):
    result = {key: getattr(job, key) for key in (
        "id", "title", "rights", "language", "parser", "status", "action", "operation",
        "source_sha256", "created_at", "updated_at", "revision", "pages", "error",
    )}
    result["downloads"] = []
    if job.export_key and job.status == "ready":
        path = job.directory / "exports" / job.export_key / "manifest.json"
        with suppress(OSError, ValueError, KeyError):
            result["downloads"] = sorted(json.loads(path.read_text())["files"])
    return result


def _save_upload(upload, target):
    remaining = UPLOAD_LIMIT
    with target.open("xb") as output:
        while data := upload.file.read(1024 * 1024):
            remaining -= len(data)
            if remaining < 0:
                raise HTTPException(413, "单个文件超过 128 MiB")
            output.write(data)
    if remaining == UPLOAD_LIMIT:
        raise HTTPException(422, "文件为空")


@app.get("/api/health")
def health():
    with Session() as session:
        session.execute(text("SELECT 1"))
    if not EPUBCHECK.is_file():
        raise HTTPException(503, "EPUBCheck 不可用")
    return {"status": "ok", "mineru_local": _mineru_available()}


@app.get("/api/jobs")
def jobs(limit: int = 100):
    with Session() as session:
        rows = session.scalars(select(Job).order_by(Job.created_at.desc()).limit(max(1, min(limit, 100))))
        return [_view(row) for row in rows]


@app.post("/api/jobs", status_code=202)
def create_job(pdf_file: UploadFile, rights: str = Form(min_length=1, max_length=500),
               title: str = Form(default="", max_length=300), language: str = Form(default="en"),
               parser: Literal["native", "mineru", "marker", "paddleocr"] = Form(default="native"),
               parser_file: UploadFile | None = None):
    if not rights.strip() or not all(ord(char) >= 32 for char in rights) or not re.fullmatch(
        r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language
    ) or len(language) > 64:
        raise HTTPException(422, "请填写合法使用说明及有效语言标签")
    extension = Path(parser_file.filename or "").suffix.lower() if parser_file else ""
    allowed = (".zip", ".json") if parser == "mineru" else (".json",)
    if parser_file and (parser == "native" or extension not in allowed):
        raise HTTPException(422, "解析器与结果文件格式不匹配")
    if parser != "native" and not parser_file and (parser != "mineru" or not _mineru_available()):
        raise HTTPException(422, "请提供对应解析器的本地结果文件")
    identifier = str(uuid4())
    directory = DATA / identifier
    directory.mkdir()
    try:
        path = directory / "input.pdf"
        _save_upload(pdf_file, path)
        try:
            with PDF_LOCK, pdf.open(path) as document:
                inspect_pdf(document)
        except (ValueError, RuntimeError) as error:
            raise HTTPException(422, f"PDF 无法接收：{error}") from error
        if parser_file:
            _save_upload(parser_file, directory / f"parser{extension}")
        job = Job(id=identifier, title=title.strip() or Path(pdf_file.filename or "Document.pdf").stem[:300],
                  rights=rights.strip(), language=language, parser=parser, has_sidecar=bool(parser_file),
                  source_sha256=digest_file(path))
        schedule(job, "prepare", {"sidecar_extension": extension})
        with Session.begin() as session:
            session.add(job)
    except Exception:
        shutil.rmtree(directory)
        raise
    return _view(job)


@app.get("/api/jobs/{identifier}")
def job_info(identifier: UUID):
    with Session() as session:
        return _view(_job(session, identifier))


def _current_book(job):
    if not job.revision:
        raise HTTPException(409, "解析完成后可查看内容")
    try:
        return read_revision(job.directory, job.revision)
    except (OSError, ValueError) as error:
        raise HTTPException(409, "修订文件无法读取，请重新解析") from error


@app.get("/api/jobs/{identifier}/book")
def book_info(identifier: UUID):
    with Session() as session:
        job = _job(session, identifier)
    book, _ = _current_book(job)
    return {"revision": book.revision, "parent_revision": book.parent_revision,
            "outline": book.outline,
            "pages": [{"number": p.number, "fallback": any(b.kind == "page" for b in p.blocks)}
                      for p in book.pages]}


@app.get("/api/jobs/{identifier}/pages/{number}")
def page_info(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    book, _ = _current_book(job)
    if not 1 <= number <= len(book.pages):
        raise HTTPException(404, "页面不存在")
    return book.pages[number - 1]


@app.get("/api/jobs/{identifier}/pages/{number}/original")
def page_picture(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    book, _ = _current_book(job)
    if not 1 <= number <= len(book.pages):
        raise HTTPException(404, "页面不存在")
    with PDF_LOCK, pdf.open(job.directory / "source.pdf") as document:
        page = document[number - 1]
        scale = min(2, 1600 / page.rect.width, 2000 / page.rect.height)
        pixels = page.get_pixmap(matrix=pdf.Matrix(scale, scale)).tobytes("png")
    return Response(pixels, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@app.get("/api/jobs/{identifier}/assets/{name}")
def asset(identifier: UUID, name: str):
    if not ACCEPTED_ASSET.fullmatch(name):
        raise HTTPException(404, "资源不存在")
    with Session() as session:
        job = _job(session, identifier)
    book, directory = _current_book(job)
    lookup = {b.asset.filename: b.asset.media_type for p in book.pages for b in p.blocks if b.asset}
    if name not in lookup:
        raise HTTPException(404, "资源不存在")
    return FileResponse(directory / name, media_type=lookup[name],
                        headers={"Content-Security-Policy": "default-src 'none'; img-src data:; sandbox"})


class ExportRequest(BaseModel):
    revision: str = Field(pattern=rf"^{REVISION}$")
    kindle: bool = True


class ReviewRequest(BaseModel):
    revision: str = Field(pattern=rf"^{REVISION}$")
    page: int = Field(ge=1)
    order: list[str] | None = None
    use_source_image: bool = False


def _queue_review_action(identifier, action, payload):
    with Session.begin() as session:
        job = _job(session, identifier, lock=True)
        if job.status not in ("review", "ready", "failed") or job.revision != payload["revision"]:
            raise HTTPException(409, "作业仍在处理，或复核版本已更新")
        schedule(job, action, payload)
    return _view(job)


@app.post("/api/jobs/{identifier}/review", status_code=202)
def review(identifier: UUID, body: ReviewRequest):
    if (body.order is None) == (not body.use_source_image):
        raise HTTPException(422, "请选择一种复核操作")
    return _queue_review_action(identifier, "review", body.model_dump())


@app.post("/api/jobs/{identifier}/export", status_code=202)
def publish(identifier: UUID, body: ExportRequest):
    return _queue_review_action(identifier, "export", body.model_dump())


@app.post("/api/jobs/{identifier}/retry", status_code=202)
def retry(identifier: UUID):
    with Session.begin() as session:
        job = _job(session, identifier, lock=True)
        if job.status != "failed":
            raise HTTPException(409, "仅失败的步骤支持手动重试")
        schedule(job, job.action, job.payload)
    return _view(job)


@app.get("/api/jobs/{identifier}/download/{name}")
def download(identifier: UUID, name: str):
    with Session() as session:
        job = _job(session, identifier)
    if name in ("bookir.json", "quality.json", "source.pdf"):
        book, _ = _current_book(job)
        if name == "source.pdf":
            path = job.directory / name
        else:
            path = job.directory / "revisions" / book.revision / name
        return FileResponse(path, filename=name)
    if name not in ("book.epub", "book.azw3", "epubcheck.txt", "calibre.txt") or job.status != "ready":
        raise HTTPException(404, "文件未发布")
    directory = job.directory / "exports" / job.export_key
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        if manifest["revision"] != job.revision or manifest["files"][name] != digest_file(directory / name):
            raise ValueError("Published file does not pass integrity verification")
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(404, "文件未发布或完整性校验失败") from error
    return FileResponse(directory / name, filename=name)


frontend = Path(os.getenv("BOOKFORGE_FRONTEND", "frontend/dist")).resolve()
if frontend.is_dir():
    app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
