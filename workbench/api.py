"""Loopback workbench API for uploading, reviewing and publishing a PDF."""

import asyncio
import base64
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from html import escape
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from fastapi import FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator
import pymupdf as pdf
from sqlalchemy import func, select, text
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.background import BackgroundTask

from bookforge.convert import read_revision
from bookforge.epub import epub_style, page_xhtml
from bookforge.extract import digest_file, inspect_pdf
from bookforge.ir import BlockId
from bookforge.layout_settings import LAYOUT, LayoutSettings
from bookforge.notes import margin_number_ids, note_groups, page_without_numeric_margin_notes
from bookforge.review import describe_change, latest_manual_changes, review_chain

from . import epub_conversion
from .bookshelf import KINDLE_CSS, index_epub
from .devices import device_snapshot
from .progress import mineru_progress, scan_timing
from .recognition import needs_review, raw_recognition, recognition_issues
from .request_limits import RequestBodyLimit
from .storage import (DATA, EPUBCHECK, Job, Session, file_lock, initialize, read_layout_settings,
                      read_system_settings, save_layout_settings, save_system_settings, worker_lock)
from .system_settings import MIB, SYSTEM, SystemSettings
from .worker import (ADVANCED_MODEL, QUEUE, automatic_scan, job_system_settings,
                     dispatch, scan_checkpoints, scan_mode, scan_ranges, schedule)

PDF_LOCK = Lock()
LOGGER = logging.getLogger(__name__)
REVISION = r"[0-9a-f]{64}"
ACCEPTED_ASSET = re.compile(rf"{REVISION}\.(png|jpg|svg)")
ScanMode = Literal["basic", "advanced"]


def _basic_available():
    executable = os.getenv("BOOKFORGE_MINERU_BIN")
    models = Path(os.environ.get("MINERU_HOME", Path.home() / ".cache" / "mineru")) / "models"
    return bool(executable and os.access(executable, os.X_OK)
                and (models / "MinerU-4_models_onnx/.mineru_files.json").is_file())


def _advanced_available():
    if os.getenv("BOOKFORGE_ADVANCED_DEVICE") != "gpu" or not _basic_available():
        return False
    directory = Path(os.environ.get("MINERU_HOME", Path.home() / ".cache" / "mineru")) / "models" / ADVANCED_MODEL
    try:
        manifest = json.loads((directory / ".mineru_complete").read_text(encoding="utf-8"))
        weights = ("MinerU2.5-Pro-2605-1.2B-Q8_0.gguf", "mmproj-MinerU2.5-Pro-2605-1.2B-Q8_0.gguf")
        return all((directory / name).stat().st_size == manifest["files"][name] > 0 for name in weights)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _require_scan_mode(mode):
    if mode == "advanced" and not _advanced_available():
        raise HTTPException(422, "本机 MinerU Advanced GPU 不可用")
    if mode == "basic" and not _basic_available():
        raise HTTPException(422, "本机 MinerU Basic CPU 不可用")


async def reconcile():
    while True:
        try:
            await asyncio.to_thread(dispatch)
        except Exception:
            LOGGER.exception("BookForge dispatch failed")
        try:
            await asyncio.to_thread(_purge_deleted_projects)
        except Exception:
            LOGGER.exception("BookForge project cleanup failed")
        await asyncio.sleep(2)


@asynccontextmanager
async def lifespan(app):
    initialize()
    scheduler = asyncio.create_task(reconcile())
    converter = asyncio.create_task(epub_conversion.run_queue())
    try:
        yield
    finally:
        scheduler.cancel()
        converter.cancel()
        await asyncio.gather(scheduler, converter, return_exceptions=True)


app = FastAPI(title="BookForge AI", lifespan=lifespan)
app.add_middleware(RequestBodyLimit)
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
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _job(session, identifier, *, lock=False):
    row = session.get(Job, str(identifier), with_for_update=lock)
    if row is None or row.status == "deleting":
        raise HTTPException(404, "作业不存在")
    return row


def _purge_deleted_projects():
    with Session.begin() as session:
        rows = session.scalars(select(Job).where(Job.status == "deleting")
                               .order_by(Job.updated_at).limit(20).with_for_update(skip_locked=True)).all()
        for job in rows:
            with worker_lock(job.directory, blocking=False) as acquired:
                if not acquired and job.directory.exists():
                    continue
                with file_lock(job.directory / ".gpu-assist.lock", blocking=False) as idle:
                    if not idle and job.directory.exists():
                        continue
                    try:
                        shutil.rmtree(job.directory)
                    except FileNotFoundError:
                        if job.directory.exists():
                            continue
                    except OSError:
                        LOGGER.exception("Could not remove files for project %s", job.id)
                        continue
            session.delete(job)


def _published(job):
    return job.export_key and job.status == "ready"


def _batch_progress(checkpoints, first, last, started_at, gpu=None):
    stage, extracted = mineru_progress(checkpoints / f"{first}-{last}.log",
                                       started_at=started_at, batch_size=last - first + 1)
    result = {"first": first, "last": last, "stage": stage}
    if extracted is not None:
        result["extracted"] = extracted
    if gpu is not None:
        result["gpu"] = gpu
    return result


def _active_batches(job, checkpoints, pending):
    active = []
    for first, last in pending:
        span = f"{first}-{last}"
        with suppress(OSError, ValueError, KeyError, TypeError):
            marker = json.loads((checkpoints / f"{span}.active.json").read_text(encoding="utf-8"))
            lock = checkpoints / f"{span}.lock"
            if marker["operation"] != job.operation or marker["started_at"] < job.updated_at or not lock.is_file():
                continue
            with file_lock(lock, blocking=False) as free:
                if not free:
                    active.append(_batch_progress(checkpoints, first, last, marker["started_at"], marker.get("gpu")))
    return active


def _processing_progress(job):
    progress = {"stage": "queued" if job.status == "queued" else "processing"}
    running = job.status == "running"
    if running:
        progress["elapsed_seconds"] = max(0, int(time() - job.updated_at))
    else:
        progress["queued_seconds"] = max(0, int(time() - job.payload.get("queued_at", job.updated_at)))
        progress["pending_dispatch"] = job.pending

    scan = None
    if automatic_scan(job) and job.pages:
        mode = scan_mode(job)
        checkpoints = scan_checkpoints(job.directory, mode=mode, ocr=job.parser == "ocr")
        spans = scan_ranges(mode, job.pages, job.page_ranges, settings=job_system_settings(job),
                            workers=job.payload.get("scan_workers", 1))
        pending = [(first, last) for first, last in spans
                   if not (checkpoints / f"{first}-{last}.json").is_file()]
        total = sum(last - first + 1 for first, last in spans)
        completed = total - sum(last - first + 1 for first, last in pending)
        scan = {"completed": completed, "total": total}
        if pending:
            first, last = pending[0]
            if running:
                batches = _active_batches(job, checkpoints, pending)
                if not batches:
                    batches = [_batch_progress(checkpoints, first, last, job.updated_at)]
                progress.update(stage=batches[0]["stage"], batch=batches[0], batches=batches)
                scan["remaining_seconds"] = scan_timing(spans, checkpoints, job.updated_at,
                                                        progress["elapsed_seconds"], batches)
            else:
                progress["batch"] = {"first": first, "last": last}
        elif running:
            progress["stage"] = "preparing_preview"
    elif running and job.action in ("prepare", "export"):
        progress["stage"] = "preparing_preview" if job.action == "prepare" else "exporting"
    return progress, scan


def _view(job):
    result = {key: getattr(job, key) for key in (
        "id", "title", "rights", "language", "parser", "status", "action", "operation",
        "source_sha256", "created_at", "updated_at", "revision", "pages", "error",
    )}
    result["downloads"] = []
    result["author"] = (job.payload or {}).get("author", "")
    result["page_ranges"] = job.page_ranges
    result["scan_mode"] = scan_mode(job) if not job.has_sidecar and job.parser in ("ocr", "mineru") else None
    if job.status in ("queued", "running"):
        result["task_progress"], scan = _processing_progress(job)
        if scan:
            result["scan_progress"] = scan
    if _published(job):
        path = job.directory / "exports" / job.export_key / "manifest.json"
        with suppress(OSError, ValueError, KeyError):
            result["downloads"] = sorted(json.loads(path.read_text())["files"])
    return result


def _save_upload(upload, target, *, limit, label):
    if upload.size is not None and upload.size > limit:
        raise HTTPException(413, f"{label}超过 {limit // MIB} MiB")
    remaining = limit
    with target.open("xb") as output:
        while data := upload.file.read(MIB):
            remaining -= len(data)
            if remaining < 0:
                raise HTTPException(413, f"{label}超过 {limit // MIB} MiB")
            output.write(data)
    if remaining == limit:
        raise HTTPException(422, "文件为空")


def _parse_page_ranges(value, count):
    if not value or not value.strip():
        return None
    spans = []
    for part in re.split(r"[,，、]", value):
        match = re.fullmatch(r"\s*([0-9]+)(?:\s*[-–—]\s*([0-9]+))?\s*", part)
        if not match:
            raise HTTPException(422, "转换页码格式有误，请输入如 2-5,9")
        first = int(match[1])
        last = int(match[2] or match[1])
        if first > last:
            raise HTTPException(422, "转换页码的起始页不能大于结束页")
        if not 1 <= first <= last <= count:
            raise HTTPException(422, f"转换页码须在 1 到 {count} 之间")
        spans.append((first, last))

    merged = []
    for first, last in sorted(spans):
        if merged and first <= merged[-1][1] + 1:
            merged[-1][1] = max(last, merged[-1][1])
        else:
            merged.append([first, last])
    return None if merged == [[1, count]] else merged


@app.get("/api/health")
def health():
    with Session() as session:
        session.execute(text("SELECT 1"))
    if not EPUBCHECK.is_file():
        raise HTTPException(503, "EPUBCheck 不可用")
    return {"status": "ok", "mineru_local": _basic_available(), "mineru_advanced_local": _advanced_available()}


@app.get("/api/devices")
def devices():
    snapshot = device_snapshot(QUEUE)
    with Session() as session:
        counts = dict(session.execute(select(Job.status, func.count()).where(
            Job.status.in_(("queued", "running"))).group_by(Job.status)).all())
    return {**snapshot, "basic": _basic_available(), "advanced": _advanced_available(),
            "queued": counts.get("queued", 0), "running": counts.get("running", 0)}


@app.get("/api/layout-settings")
def layout_settings():
    return {"values": read_layout_settings(), "defaults": LAYOUT,
            "fields": LayoutSettings.model_json_schema()["properties"]}


@app.post("/api/layout-settings")
def update_layout_settings(layout: LayoutSettings):
    save_layout_settings(layout)
    return {"values": layout}


@app.get("/api/system-settings")
def system_settings():
    return {"values": read_system_settings(), "defaults": SYSTEM,
            "fields": SystemSettings.model_json_schema()["properties"]}


@app.post("/api/system-settings")
def update_system_settings(settings: SystemSettings):
    save_system_settings(settings)
    return {"values": settings}


@app.get("/api/jobs")
def jobs(limit: int = 100, q: str = Query(default="", max_length=300),
         status: Literal["queued", "running", "review", "ready", "failed"] | None = None,
         page: int | None = Query(default=None, ge=1), page_size: int = Query(default=10, ge=1, le=100)):
    statement = select(Job).where(Job.status != "deleting")
    if q.strip():
        statement = statement.where(func.lower(Job.title).contains(q.strip().lower(), autoescape=True))
    if status:
        statement = statement.where(Job.status == status)
    ordered = statement.order_by(Job.created_at.desc(), Job.id.desc())
    with Session() as session:
        if page is None:
            return [_view(row) for row in session.scalars(ordered.limit(max(1, min(limit, 100))))]
        total = session.scalar(select(func.count()).select_from(statement.subquery()))
        page = min(page, max(1, (total + page_size - 1) // page_size))
        rows = session.scalars(ordered.offset((page - 1) * page_size).limit(page_size)).all()
        groups = dict(session.execute(select(Job.status, func.count()).where(Job.status != "deleting")
                                      .group_by(Job.status)).all())
        return {"jobs": [_view(row) for row in rows], "total": total, "page": page,
                "stats": {"total": sum(groups.values()), "processing": groups.get("queued", 0) + groups.get("running", 0),
                          "review": groups.get("review", 0)}}


@app.post("/api/jobs", status_code=202)
def create_job(request: Request, pdf_file: UploadFile, rights: str | None = Form(default=None, min_length=1, max_length=500),
               title: str = Form(default="", max_length=300), language: str = Form(default="en"),
               parser: Literal["mineru", "marker", "paddleocr", "ocr"] = Form(default="ocr"),
               parser_file: UploadFile | None = None, mode: ScanMode | None = Form(default=None),
               page_range: str | None = Form(default=None, max_length=200)):
    settings = request.state.system_settings
    if rights is not None and (not rights.strip() or any(ord(char) < 32 for char in rights)):
        raise HTTPException(422, "内容使用说明格式无效")
    if len(language) > 64 or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language):
        raise HTTPException(422, "请填写有效语言标签")
    extension = Path(parser_file.filename or "").suffix.lower() if parser_file else ""
    allowed = (".zip", ".json") if parser == "mineru" else (".json",)
    if parser_file and (parser == "ocr" or extension not in allowed):
        raise HTTPException(422, "解析器与结果文件格式不匹配")
    if not parser_file:
        if parser not in ("ocr", "mineru"):
            raise HTTPException(422, "请提供对应解析器的本地结果文件")
        mode = mode or ("advanced" if _advanced_available() else "basic")
        _require_scan_mode(mode)
    identifier = str(uuid4())
    directory = DATA / identifier
    directory.mkdir()
    try:
        path = directory / "input.pdf"
        _save_upload(pdf_file, path, limit=settings.pdf_upload_mib * MIB, label="PDF 文件")
        try:
            with PDF_LOCK, pdf.open(path) as document:
                inspect_pdf(document)
                pages = document.page_count
        except (ValueError, RuntimeError) as error:
            raise HTTPException(422, f"PDF 无法接收：{error}") from error
        page_ranges = _parse_page_ranges(page_range, pages)
        if parser_file:
            _save_upload(parser_file, directory / f"parser{extension}",
                         limit=settings.parser_upload_mib * MIB, label="模型结果文件")
        job = Job(id=identifier, title=title.strip() or Path(pdf_file.filename or "Document.pdf").stem[:300],
                  rights=rights.strip() if rights is not None else "",
                  language=language, parser=parser, has_sidecar=bool(parser_file),
                  source_sha256=digest_file(path), pages=pages)
        payload = {"sidecar_extension": extension} if parser_file else {"scan_mode": mode}
        if page_ranges is not None:
            payload["page_ranges"] = page_ranges
        schedule(job, "prepare", payload)
        with Session.begin() as session:
            session.add(job)
    except Exception:
        shutil.rmtree(directory)
        raise
    return _view(job)


@app.get("/api/jobs/{identifier}")
def job_info(identifier: UUID):
    with Session() as session:
        job = _job(session, identifier)
        result = _view(job)
        if job.status == "queued":
            others = session.execute(select(Job.status, Job.updated_at, Job.pending).where(
                Job.id != job.id, Job.status.in_(("queued", "running")))).all()
            result["task_progress"].update(
                running_jobs=sum(row.status == "running" for row in others),
                earlier_jobs=sum(row.status == "queued" and not row.pending
                                 and (job.pending or row.updated_at < job.updated_at) for row in others))
        return result


def _mark_projects_for_deletion(ids):
    with Session.begin() as session:
        rows = session.scalars(select(Job).where(Job.id.in_(ids)).order_by(Job.id).with_for_update()).all()
        if any(job.status not in ("review", "ready", "failed", "deleting") for job in rows):
            raise HTTPException(409, "选中的项目仍有正在处理的任务，请等待完成后再删除")
        for job in rows:
            job.status = "deleting"


class ProjectDeletion(BaseModel):
    ids: list[UUID] = Field(min_length=1)


@app.post("/api/jobs/batch-delete", status_code=202)
def delete_projects(body: ProjectDeletion):
    ids = list(dict.fromkeys(str(identifier) for identifier in body.ids))
    _mark_projects_for_deletion(ids)
    return {"ids": ids}


@app.delete("/api/jobs/{identifier}", status_code=202)
def delete_project(identifier: UUID):
    _mark_projects_for_deletion([str(identifier)])
    return {"id": str(identifier)}


_PREVIEW_LOCK = Lock()


@lru_cache(maxsize=2)
def _preview_revision(directory, revision, files):
    # Shared only by read-only views. A miss revalidates the PDF, BookIR and
    # every referenced asset using the same checks as a fresh revision read.
    return read_revision(directory, revision)


def _preview_files(directory, revision):
    def version(path):
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns

    base = directory / "revisions" / revision
    with os.scandir(base / "assets") as entries:
        assets = tuple(sorted((entry.name, version(entry)) for entry in entries))
    return version(directory / "source.pdf"), version(base / "bookir.json"), assets


def _current_book(job, *, preview=False):
    if not job.revision or not re.fullmatch(REVISION, job.revision):
        raise HTTPException(409, "解析完成后可查看内容")
    try:
        if preview:
            files = _preview_files(job.directory, job.revision)
            # Adjacent page images, metadata and XHTML can arrive together.
            with _PREVIEW_LOCK:
                return _preview_revision(job.directory, job.revision, files)
        return read_revision(job.directory, job.revision)
    except (OSError, ValueError) as error:
        raise HTTPException(409, "修订文件无法读取，请重新解析") from error


def _require_selected_page(job, number):
    if job.page_ranges and not any(first <= number <= last for first, last in job.page_ranges):
        raise HTTPException(404, "该页不在项目的转换范围内")


def _current_page(job, number):
    _require_selected_page(job, number)
    book, _ = _current_book(job, preview=True)
    page = book.page_by_number(number)
    if page is None:
        raise HTTPException(404, "页面不存在")
    return book, page


@app.get("/api/jobs/{identifier}/book")
def book_info(identifier: UUID):
    with Session() as session:
        job = _job(session, identifier)
    book, _ = _current_book(job, preview=True)
    corrected = {change["page"] for change in latest_manual_changes(review_chain(job.directory, book.revision))}
    layout = read_layout_settings()
    pages = []
    for original in book.pages:
        if original.outside_page_range:
            continue
        p = page_without_numeric_margin_notes(original, layout)
        pages.append({
            "number": p.number, "width": p.width, "height": p.height, "excluded": p.excluded,
            "fallback": any(b.kind == "page" for b in p.blocks),
            "corrected": p.number in corrected, "omitted": bool(p.omissions),
            "has_image": any(b.asset for b in p.blocks),
            "needs_review": any(needs_review(b) for b in p.blocks),
            "ocr_issues": any(recognition_issues(p)),
        })
    return {"revision": book.revision, "parent_revision": book.parent_revision,
            "outline": book.outline, "source_page_count": book.pdf_page_count, "pages": pages}


@app.get("/api/jobs/{identifier}/pages/{number}")
def page_info(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    _, page = _current_page(job, number)
    page = page_without_numeric_margin_notes(page, read_layout_settings())
    return {**page.model_dump(mode="json"),
            "ocr_issues": list(recognition_issues(page)),
            "review_blocks": [b.id for b in page.blocks if needs_review(b)],
            "note_groups": [[block.id for block in group] for group in note_groups(page)],
            "margin_numbers": list(margin_number_ids(page))}


@app.get("/api/jobs/{identifier}/pages/{number}/ocr")
def original_ocr(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    book, page = _current_page(job, number)
    return raw_recognition(job, book, page)


@app.get("/api/jobs/{identifier}/pages/{number}/history")
def page_history(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    _require_selected_page(job, number)
    if not job.revision or not 1 <= number <= (job.pages or 0):
        raise HTTPException(404, "页面不存在")
    chain = review_chain(job.directory, job.revision)
    return {"revision": job.revision,
            "changes": [describe_change(record) for record in latest_manual_changes(chain, number)]}


@app.get("/api/jobs/{identifier}/history")
def book_history(identifier: UUID):
    with Session() as session:
        job = _job(session, identifier)
    if not job.revision:
        raise HTTPException(404, "项目尚无可复核版本")
    chain = review_chain(job.directory, job.revision)
    return {"revision": job.revision, "changes": [describe_change(record) for record in latest_manual_changes(chain)]}


@app.get("/api/jobs/{identifier}/pages/{number}/thumbnail")
def page_thumbnail(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    _current_page(job, number)
    source = job.directory / "source.pdf"
    with PDF_LOCK:
        try:
            with pdf.open(source) as document:
                page = document[number - 1]
                scale = min(192 / page.rect.width, 260 / page.rect.height)
                pixels = page.get_pixmap(matrix=pdf.Matrix(scale, scale)).tobytes("jpeg", jpg_quality=80)
        except (OSError, ValueError) as error:
            raise HTTPException(409, "无法读取缩略图") from error
    return Response(pixels, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/jobs/{identifier}/pages/{number}/original")
def page_picture(identifier: UUID, number: int, size: Literal["preview", "detail"] = "preview"):
    with Session() as session:
        job = _job(session, identifier)
    _current_page(job, number)
    with PDF_LOCK, pdf.open(job.directory / "source.pdf") as document:
        page = document[number - 1]
        scale = min(2, 1600 / page.rect.width, 2000 / page.rect.height)
        if size == "detail":
            scale = min(4, 2400 / page.rect.width, 3200 / page.rect.height)
        pixels = page.get_pixmap(matrix=pdf.Matrix(scale, scale)).tobytes("png")
    return Response(pixels, media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@app.get("/api/jobs/{identifier}/pages/{number}/epub-source")
def epub_source(identifier: UUID, number: int):
    with Session() as session:
        job = _job(session, identifier)
    book, page = _current_page(job, number)
    layout = read_layout_settings()
    return {"revision": book.revision, "xhtml": page_xhtml(book, page, layout=layout),
            "css": epub_style(layout)}


@app.get("/api/jobs/{identifier}/assets/{name}")
def asset(identifier: UUID, name: str):
    if not ACCEPTED_ASSET.fullmatch(name):
        raise HTTPException(404, "资源不存在")
    with Session() as session:
        job = _job(session, identifier)
    book, directory = _current_book(job, preview=True)
    lookup = {b.asset.filename: b.asset.media_type for p in book.pages for b in p.blocks if b.asset}
    if name not in lookup:
        raise HTTPException(404, "资源不存在")
    return FileResponse(directory / name, media_type=lookup[name],
                        headers={"Content-Security-Policy": "default-src 'none'; img-src data:; sandbox"})


class ExportRequest(BaseModel):
    revision: str = Field(pattern=rf"^{REVISION}$")
    kindle: bool = True
    author: str = Field(default="", max_length=300)


class TextCorrection(BaseModel):
    block: BlockId
    text: str = Field(min_length=1)


class LineDeletion(BaseModel):
    block: BlockId
    start: int = Field(ge=0)
    end: int = Field(ge=1)


class SourceCrop(BaseModel):
    block: BlockId | None = None
    before: BlockId | None = None
    bbox: tuple[float, float, float, float] | None = None
    label: str | None = Field(default=None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def valid_target(self):
        if (self.block and self.before) or (not self.block and self.bbox is None):
            raise ValueError("Choose an existing block or provide a rectangle for the new crop")
        return self


class NoteAction(BaseModel):
    block: BlockId
    action: Literal["up", "down", "delete"]


class ReviewRequest(BaseModel):
    revision: str = Field(pattern=rf"^{REVISION}$")
    page: int = Field(ge=1)
    order: list[str] | None = None
    use_source_image: bool = False
    text_edit: TextCorrection | None = None
    line_delete: LineDeletion | None = None
    source_crops: list[SourceCrop] | None = Field(default=None, min_length=1, max_length=20)
    excluded: bool | None = None
    page_source: str | None = Field(default=None, min_length=1, max_length=2_000_000)
    note_action: NoteAction | None = None


class UndoRequest(BaseModel):
    revision: str = Field(pattern=rf"^{REVISION}$")
    page: int = Field(ge=1)
    change: str = Field(pattern=rf"^{REVISION}$")


def _queue_review_action(identifier, action, payload):
    with Session.begin() as session:
        job = _job(session, identifier, lock=True)
        if job.status not in ("review", "ready", "failed") or job.revision != payload["revision"]:
            raise HTTPException(409, "作业仍在处理，或复核版本已更新")
        if action in ("review", "undo"):
            _require_selected_page(job, payload["page"])
        schedule(job, action, payload)
    return _view(job)


@app.post("/api/jobs/{identifier}/review", status_code=202)
def review(request: Request, identifier: UUID, body: ReviewRequest):
    if sum((body.order is not None, body.use_source_image, body.text_edit is not None, bool(body.source_crops),
            body.excluded is not None, body.page_source is not None, body.note_action is not None,
            body.line_delete is not None)) != 1:
        raise HTTPException(422, "请选择一种复核操作")
    limit = request.state.system_settings.text_correction_chars
    if body.text_edit is not None and len(body.text_edit.text) > limit:
        raise HTTPException(422, f"文字不能超过 {limit} 个字符。")
    return _queue_review_action(identifier, "review", body.model_dump())


@app.post("/api/jobs/{identifier}/undo", status_code=202)
def undo(identifier: UUID, body: UndoRequest):
    return _queue_review_action(identifier, "undo", body.model_dump())


@app.post("/api/jobs/{identifier}/export", status_code=202)
def publish(identifier: UUID, body: ExportRequest):
    payload = body.model_dump()
    if "author" in body.model_fields_set:
        payload["author"] = body.author.strip()
    else:
        del payload["author"]
    return _queue_review_action(identifier, "export", payload)


@app.post("/api/jobs/{identifier}/retry", status_code=202)
def retry(request: Request, identifier: UUID):
    with Session.begin() as session:
        job = _job(session, identifier, lock=True)
        if job.status != "failed":
            raise HTTPException(409, "仅失败的步骤支持手动重试")
        schedule(job, job.action, {**job.payload, "system": request.state.system_settings.model_dump()})
    return _view(job)


class ScanRequest(BaseModel):
    mode: ScanMode | None = None


@app.post("/api/jobs/{identifier}/ocr", status_code=202)
def recognize_scanned_project(identifier: UUID, body: ScanRequest | None = None):
    mode = body.mode if body and body.mode else ("advanced" if _advanced_available() else "basic")
    _require_scan_mode(mode)
    with Session.begin() as session:
        job = _job(session, identifier, lock=True)
        if job.status not in ("review", "ready", "failed"):
            raise HTTPException(409, "请等待当前处理结束")
        job.parser = "ocr"
        job.has_sidecar = False
        schedule(job, "prepare", {"scan_mode": mode})
    return _view(job)


def _published_file(job, name):
    if name not in ("book.epub", "book.azw3", "epubcheck.txt", "calibre.txt") or not _published(job):
        raise HTTPException(404, "文件未发布")
    directory = job.directory / "exports" / job.export_key
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        if manifest["revision"] != job.revision or manifest["files"][name] != digest_file(directory / name):
            raise ValueError("Published file does not pass integrity verification")
    except (OSError, ValueError, KeyError) as error:
        raise HTTPException(404, "文件未发布或完整性校验失败") from error
    return directory / name


@app.post("/api/epub-conversions", status_code=202)
def create_epub_conversion(request: Request, epub_file: UploadFile):
    directory = epub_conversion.ROOT / str(uuid4())
    directory.mkdir(mode=0o700, parents=True)
    try:
        title = epub_conversion.book_title(epub_file.filename)
        _save_upload(epub_file, directory / "input.epub",
                     limit=request.state.system_settings.gateway_request_mib * MIB, label="EPUB")
        return epub_conversion.submit(directory, title)
    except epub_conversion.ConversionError as error:
        raise HTTPException(422, str(error)) from error
    finally:
        if not (directory / "state.json").is_file():
            shutil.rmtree(directory, ignore_errors=True)


def _conversion(identifier):
    directory = epub_conversion.ROOT / str(identifier)
    try:
        return directory, epub_conversion.read(directory)
    except FileNotFoundError:
        raise HTTPException(404, "转换记录不存在或已过期，请重新选择 EPUB。")


@app.get("/api/epub-conversions/{identifier}")
def conversion_status(identifier: UUID):
    _, record = _conversion(identifier)
    return JSONResponse(record, headers={"Cache-Control": "no-store"})


def _converted_book(identifier):
    directory, record = _conversion(identifier)
    try:
        return record, epub_conversion.result(directory, record)
    except epub_conversion.ConversionError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/api/epub-conversions/{identifier}/epubcheck.txt")
def conversion_report(identifier: UUID, original: bool = False):
    directory, record = _conversion(identifier)
    report = directory / ("epubcheck-original.txt" if original else "epubcheck.txt")
    if not record.get("report") or not report.is_file():
        raise HTTPException(404, "校验报告尚未生成。")
    return FileResponse(report, filename=report.name, media_type="text/plain", headers={"Cache-Control": "no-store"})


@app.get("/api/epub-conversions/{identifier}/download/repaired.epub")
def conversion_repaired(identifier: UUID):
    directory, record = _conversion(identifier)
    if not record.get("repaired_links"):
        raise HTTPException(404, "此任务没有可下载的修复副本。")
    try:
        book = epub_conversion.result(directory, record, repaired=True)
    except epub_conversion.ConversionError as error:
        raise HTTPException(409, str(error)) from error
    return FileResponse(book, filename=record["title"] + "（目录已修复）.epub",
                        media_type="application/epub+zip", headers={"Cache-Control": "no-store"})


@app.get("/api/epub-conversions/{identifier}/download/book.azw3")
def conversion_download(identifier: UUID, edition: str | None = None):
    record, book = _converted_book(identifier)
    if edition is not None and edition != record["sha256"]:
        raise HTTPException(409, "文件已更新，请重新传到 Kindle。")
    return FileResponse(book, filename=record["title"] + ".azw3",
                        media_type="application/vnd.amazon.mobi8-ebook", headers={"Cache-Control": "no-store"})


@app.get("/api/epub-conversions/{identifier}/kindle-usb")
def conversion_usb(identifier: UUID, archive: bool = False):
    record, book = _converted_book(identifier)
    return _kindle_usb(book, identifier, record["sha256"], record["title"], archive)


@app.get("/api/jobs/{identifier}/kindle-usb")
def kindle_usb(identifier: UUID, archive: bool = False):
    with Session() as session:
        job = _job(session, identifier)
    book = _published_file(job, "book.azw3")
    return _kindle_usb(book, identifier, job.export_key, job.title, archive)


def _kindle_usb(book, identifier, edition, title, archive):
    try:
        result = subprocess.run(["calibre-debug", "-e", str(Path(__file__).with_name("kindle_thumbnail.py")),
                                 "--", str(book)], capture_output=True, check=True, timeout=60)
        thumbnail = json.loads(result.stdout)
        if thumbnail and not re.fullmatch(r"thumbnail_[a-zA-Z0-9_-]+_portrait\.jpg", thumbnail["name"]):
            raise ValueError("Invalid device thumbnail name")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        raise HTTPException(500, "无法读取 Kindle 封面信息，请重新导出后重试。") from error

    filename = f"BookForge-{identifier}.azw3"
    if not archive:
        return {"filename": filename, "edition": edition, "thumbnail": thumbnail}
    with NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with ZipFile(path, "w") as bundle:
            bundle.write(book, f"documents/{filename}")
            if thumbnail:
                bundle.writestr("system/thumbnails/" + thumbnail["name"], base64.b64decode(thumbnail["jpeg"]))
        return FileResponse(path, filename=f"{title[:60].replace('/', '-')}-Kindle.zip",
                            media_type="application/zip", background=BackgroundTask(path.unlink, missing_ok=True))
    except BaseException:
        path.unlink(missing_ok=True)
        raise


@app.get("/api/jobs/{identifier}/download/{name}")
def download(identifier: UUID, name: str, edition: str | None = None):
    with Session() as session:
        job = _job(session, identifier)
    if name in ("bookir.json", "quality.json", "source.pdf"):
        book, _ = _current_book(job)
        if name == "source.pdf":
            path = job.directory / name
        else:
            path = job.directory / "revisions" / book.revision / name
        return FileResponse(path, filename=name)
    if edition is not None and edition != job.export_key:
        raise HTTPException(409, "导出版本已更新，请重新传到 Kindle。")
    return FileResponse(_published_file(job, name), filename=name)


def _reader_edition(identifier, expected=None):
    with Session() as session:
        job = _job(session, identifier)
    if not _published(job):
        raise HTTPException(404, "请先发布 EPUB 再阅读")
    if expected and expected != job.export_key:
        raise HTTPException(409, "书籍已更新，请重新打开")
    edition = job.directory / "exports" / job.export_key
    try:
        manifest = json.loads((edition / "manifest.json").read_bytes())
        if manifest["revision"] != job.revision:
            raise ValueError("Publication does not match revision")
        path = edition / "book.epub"
        return job, path, index_epub(path, manifest["files"]["book.epub"])
    except (OSError, ValueError, KeyError, ParseError, BadZipFile) as error:
        raise HTTPException(404, "已发布的 EPUB 无法读取") from error


@app.get("/api/jobs/{identifier}/reader")
def reader_info(identifier: UUID):
    job, _, index = _reader_edition(identifier)
    return {"edition": job.export_key, "pages": list(index["pages"]),
            "cover": index["cover"], "outline": index["outline"], "css": index["css"]}


@app.get("/api/jobs/{identifier}/reader/pages/{number}")
def reader_page(identifier: UUID, number: int, edition: str):
    _, path, index = _reader_edition(identifier, edition)
    name = index["pages"].get(number)
    if name is None:
        raise HTTPException(404, "该页未收录")
    return {"xhtml": _reader_xhtml(path, name)}


def _reader_xhtml(path, name):
    try:
        with ZipFile(path) as archive:
            return archive.read("EPUB/" + name).decode("utf-8")
    except (OSError, ValueError, KeyError, BadZipFile) as error:
        raise HTTPException(404, "阅读页无法读取") from error


def _reader_image(path, index, name):
    media = index["assets"].get(name)
    if media is None:
        raise HTTPException(404, "图片不存在")
    try:
        with ZipFile(path) as archive:
            content = archive.read("EPUB/assets/" + name)
    except (OSError, ValueError, KeyError, BadZipFile) as error:
        raise HTTPException(404, "图片无法读取") from error
    return Response(content, media_type=media, headers={"Cache-Control": "private, max-age=300",
                    "Content-Security-Policy": "default-src 'none'; sandbox"})


@app.get("/api/jobs/{identifier}/reader/assets/{name}")
def reader_asset(identifier: UUID, name: str, edition: str):
    if not ACCEPTED_ASSET.fullmatch(name):
        raise HTTPException(404, "图片不存在")
    _, path, index = _reader_edition(identifier, edition)
    return _reader_image(path, index, name)


@app.get("/api/jobs/{identifier}/reader/cover")
def reader_cover(identifier: UUID):
    _, path, index = _reader_edition(identifier)
    return _reader_image(path, index, index["cover"])


def _kindle_html(title, content, css=""):
    body = (f'<!doctype html><html lang="zh-Hans"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)}</title><style>{css}\n{KINDLE_CSS}</style></head><body>{content}</body></html>')
    return HTMLResponse(body, headers={"Cache-Control": "no-store",
                        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'"})


@app.get("/api/k", response_class=HTMLResponse)
def kindle_shelf():
    with Session() as session:
        books = [_view(job) for job in session.scalars(
            select(Job).where(Job.status == "ready", Job.export_key.is_not(None))
            .order_by(Job.created_at.desc(), Job.id.desc()))]
    items = []
    for book in books:
        if "book.epub" not in book["downloads"]:
            continue
        base = f'/api/k/{book["id"]}'
        download_link = (f'<a href="{base}/book.azw3">下载 Kindle 版</a>'
                         if "book.azw3" in book["downloads"] else "")
        items.append(f'<div class="kindle-book"><h2>{escape(book["title"])}</h2>'
                     f'<div class="kindle-actions"><a href="{base}/start">阅读</a><a href="{base}">目录</a>{download_link}</div></div>')
    return _kindle_html("BookForge 书架", "<h1>BookForge 书架</h1>" + ("".join(items) or "<p>暂无已发布的书籍。</p>"))


@app.get("/api/k/{identifier}/start", response_class=RedirectResponse)
def kindle_start(identifier: UUID):
    _, _, index = _reader_edition(identifier)
    first = next(iter(index["pages"]), None)
    if first is None:
        raise HTTPException(404, "此书没有阅读页")
    return RedirectResponse(f"/api/k/{identifier}/p/{first}", status_code=302)


@app.get("/api/k/{identifier}", response_class=HTMLResponse)
def kindle_contents(identifier: UUID):
    job, _, index = _reader_edition(identifier)
    base = f"/api/k/{identifier}"
    first = next(iter(index["pages"]), None)
    if first is None:
        raise HTTPException(404, "此书没有阅读页")
    entries = []
    for item in index["outline"]:
        anchor = "#" + quote(item["target"]) if item["target"] else ""
        entries.append(f'<li style="margin-left:{min(item["level"] - 1, 5)}em">'
                       f'<a href="{base}/p/{item["page"]}{anchor}">{escape(item["title"])}</a></li>')
    return _kindle_html(job.title, f'<nav><a href="/api/k">书架</a><a href="{base}/p/{first}">从头阅读</a></nav>'
                        f'<h1>{escape(job.title)}</h1><ul class="kindle-outline">{"".join(entries)}</ul>')


@app.get("/api/k/{identifier}/p/{number}", response_class=HTMLResponse)
def kindle_page(identifier: UUID, number: int):
    job, path, index = _reader_edition(identifier)
    pages = list(index["pages"])
    name = index["pages"].get(number)
    if name is None:
        raise HTTPException(404, "该页未收录")
    xhtml = _reader_xhtml(path, name)
    content = re.search(r"<body\b[^>]*>(.*?)</body>", xhtml, re.DOTALL).group(1)
    assets = f"/api/jobs/{identifier}/reader/assets/"
    content = re.sub(r'src="assets/([^"]+)"',
                     lambda match: f'src="{assets}{quote(match[1])}?edition={job.export_key}"', content)
    at = pages.index(number)
    base = f"/api/k/{identifier}"
    previous = f'<a href="{base}/p/{pages[at - 1]}">上一页</a>' if at else '<span>上一页</span>'
    following = (f'<a href="{base}/p/{pages[at + 1]}">下一页</a>'
                 if at + 1 < len(pages) else '<span>下一页</span>')
    navigation = f'<nav>{previous}<a href="{base}">目录</a>{following}</nav>'
    return _kindle_html(job.title, navigation + f'<p>原书第 {number} 页</p><main>{content}</main>' + navigation, index["css"])


@app.api_route("/api/k/{identifier}/book.azw3", methods=["GET", "HEAD"])
def kindle_download(identifier: UUID):
    with Session() as session:
        job = _job(session, identifier)
    return FileResponse(_published_file(job, "book.azw3"), filename=f"BookForge-{str(identifier)[:8]}.azw3",
                        media_type="application/x-mobipocket-ebook")


frontend = Path(os.getenv("BOOKFORGE_FRONTEND", "frontend/dist")).resolve()
if frontend.is_dir():
    app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
