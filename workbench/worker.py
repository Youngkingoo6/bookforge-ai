"""Durable dispatch and replayable conversion tasks."""

import json
import logging
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import sleep, time
from uuid import uuid4

from celery import Celery
from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import worker_process_init
import pymupdf as pdf
from sqlalchemy import or_, select

from bookforge.adapters import ENGINES, read_document
from bookforge.convert import export, prepare, restore_reviewed_layout, revise, undo_change
from bookforge.extract import digest_file
from bookforge.layout_settings import LayoutSettings

from . import devices  # Register the read-only Celery inspection command.
from .storage import (BROKER, DATA, ENGINE, EPUBCHECK, Job, Session, file_lock, read_layout_settings,
                      read_system_settings, worker_lock)
from .system_settings import MAX_JOB_TIMEOUT_SECONDS, SYSTEM, SystemSettings

LOGGER = logging.getLogger(__name__)
ADVANCED_MODEL = "MinerU2.5-Pro-2605-1.2B-GGUF"
JOB_TIMEOUT_GRACE_SECONDS = 15
GPU_SCAN_QUEUE = "bookforge.gpu"
QUEUE = Celery("bookforge", broker=BROKER)
QUEUE.conf.update(task_acks_late=True, task_reject_on_worker_lost=True, task_ignore_result=True,
                  worker_prefetch_multiplier=1, broker_connection_retry_on_startup=True,
                  broker_transport_options={"visibility_timeout": MAX_JOB_TIMEOUT_SECONDS + JOB_TIMEOUT_GRACE_SECONDS + 60},
                  task_time_limit=SYSTEM.job_timeout_seconds + JOB_TIMEOUT_GRACE_SECONDS,
                  task_soft_time_limit=SYSTEM.job_timeout_seconds, task_default_queue="bookforge",
                  task_serializer="json", accept_content=["json"])


@worker_process_init.connect
def clean_inherited_connections(**kwargs):
    ENGINE.dispose(close=False)


def schedule(job, action, payload):
    payload = {**{key: value for key, value in (job.payload or {}).items()
                  if key in ("scan_mode", "page_ranges", "scan_workers", "author")}, **payload}
    if action == "prepare" and payload.get("scan_mode") == "advanced" and "scan_workers" not in payload:
        # Older projects may already have checkpoints under the original fixed-size plan.
        legacy = job.payload and scan_checkpoints(job.directory, mode="advanced", ocr=job.parser == "ocr").is_dir()
        payload["scan_workers"] = 1 if legacy else int(os.getenv("BOOKFORGE_SCAN_WORKERS", "1"))
    if "layout" not in payload:
        payload["layout"] = read_layout_settings().model_dump()
    if "system" not in payload:
        payload["system"] = read_system_settings().model_dump()
    job.operation = str(uuid4())
    job.status = "queued"
    job.pending = True
    job.action = action
    job.payload = payload
    job.error = None
    job.updated_at = time()
    payload["queued_at"] = job.updated_at


def automatic_scan(job):
    return job.action == "prepare" and not job.has_sidecar and job.parser in ("ocr", "mineru")


def scan_mode(job):
    return job.payload.get("scan_mode", "basic")


def job_system_settings(job):
    values = (job.payload or {}).get("system")
    return SystemSettings.model_validate(values) if values is not None else SYSTEM


def _task_time_limits(seconds):
    return {"soft_time_limit": seconds, "time_limit": seconds + JOB_TIMEOUT_GRACE_SECONDS}


def scan_batch_size(mode, settings=SYSTEM):
    return settings.advanced_batch_pages if mode == "advanced" else settings.basic_batch_pages


def scan_checkpoints(directory, *, mode, ocr):
    return directory / f"{mode}-{'ocr' if ocr else 'mineru'}-batches"


def scan_ranges(mode, count, page_ranges=None, *, settings=SYSTEM, workers=1):
    size = scan_batch_size(mode, settings)
    selected = page_ranges or [(1, count)]
    if mode != "advanced" or workers <= 1 or count == 0:
        return [(first, min(end, first + size - 1)) for start, end in selected
                for first in range(start, end + 1, size)]

    total = sum(end - start + 1 for start, end in selected)
    wave_capacity = size * workers
    waves = (total + wave_capacity - 1) // wave_capacity
    batches = min(total, waves * workers)
    base, extra = divmod(total, batches)
    # Distribute pages evenly, splitting a batch at any gap in the selected PDF pages.
    spans = []
    batch = 0
    remaining = base + (batch < extra)
    for start, end in selected:
        while start <= end:
            length = min(remaining, end - start + 1)
            spans.append((start, start + length - 1))
            start += length
            remaining -= length
            if remaining == 0:
                batch += 1
                remaining = base + (batch < extra)
    return spans


def dispatch():
    """Replay undispatched work and recover jobs whose worker disappeared."""
    with Session.begin() as session:
        jobs = session.scalars(select(Job).where(
            or_(Job.status == "running",
                (Job.status == "queued") & (Job.pending | (Job.updated_at < time() - 90)))
        ).limit(50).with_for_update(skip_locked=True)).all()
        for job in jobs:
            if job.status == "running":
                with worker_lock(job.directory, blocking=False) as acquired:
                    if not acquired:
                        continue
                    job.status = "queued"
                    job.payload = {**job.payload, "queued_at": time()}
                    job.pending = True
            try:
                settings = job_system_settings(job)
                advanced = automatic_scan(job) and scan_mode(job) == "advanced"
                timeout = settings.advanced_job_timeout_seconds if advanced else settings.job_timeout_seconds
                run_job.apply_async((job.id, job.operation), task_id=job.operation,
                                    retry=False, ignore_result=True, **_task_time_limits(timeout))
            except Exception:
                job.pending = True
                LOGGER.warning("BookForge broker unavailable", exc_info=True)
                break
            job.pending = False
            job.updated_at = time()


def _run_mineru(directory, staging, pages, *, tier, ocr=False, log_name="mineru.log",
                timeout=SYSTEM.ocr_batch_timeout_seconds):
    command = os.environ.get("BOOKFORGE_MINERU_BIN")
    if not command:
        raise ValueError("本机 MinerU 未配置")
    if tier == "advanced" and os.getenv("BOOKFORGE_ADVANCED_DEVICE") != "gpu":
        raise ValueError("本机 MinerU Advanced GPU 未配置")
    args = [command, "parse", str(directory / "input.pdf"), "--tier", tier, "--pages", pages,
            "--format", "zip", "-o", str(staging)]
    if ocr:
        args.extend(["--ocr-mode", "ocr"])
    environment = {**os.environ, "MINERU_MODEL_SMALL_BACKEND": "onnx",
                   "MINERU_MODEL_ONNX_DEVICE": "cpu", "MINERU_MODEL_SOURCE": "local",
                   "MINERU_TELEMETRY_DISABLED": "1", "MINERU_INTRA_OP_NUM_THREADS": "4",
                   "MINERU_PDF_RENDER_THREADS": "4", "OMP_NUM_THREADS": "4", "OPENBLAS_NUM_THREADS": "4"}
    if tier == "advanced":
        environment.update(MINERU_MODEL_ONNX_DEVICE="gpu", MINERU_MODEL_VLM_ENGINE="llama-cpp",
                           MINERU_LLAMA_CPP_BACKEND="vulkan", XDG_RUNTIME_DIR=str(staging.parent))
    with (directory / log_name).open("wb") as stream:
        try:
            subprocess.run(args, check=True, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT,
                           env=environment)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"OCR 第 {pages} 页批次超过 {timeout} 秒。") from error


def _scan_plan(directory, mode, ocr, source_sha256, page_ranges=None, *, settings=SYSTEM, workers=1):
    checkpoints = scan_checkpoints(directory, mode=mode, ocr=ocr)
    checkpoints.mkdir(exist_ok=True)
    with pdf.open(directory / "input.pdf") as document:
        ranges = scan_ranges(mode, document.page_count, page_ranges, settings=settings, workers=workers)
    provenance = {"tier": mode, "device": "gpu" if mode == "advanced" else "cpu",
                  "ocr": ocr, "source_sha256": source_sha256}
    return checkpoints, ranges, provenance


def _read_batch(checkpoint, first, last, provenance):
    try:
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        if (saved["metadata"]["producer"]["version"] and saved["metadata"]["bookforge"] == provenance
                and [page["page_idx"] for page in saved["pages"]] == list(range(first - 1, last))):
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _scan_batch(checkpoints, first, last, provenance, operation, *, settings=SYSTEM):
    span = f"{first}-{last}"
    checkpoint = checkpoints / f"{span}.json"
    if _read_batch(checkpoint, first, last, provenance) is not None:
        return True
    with file_lock(checkpoints / f"{span}.lock", blocking=False) as acquired:
        if not acquired:
            return False
        if _read_batch(checkpoint, first, last, provenance) is not None:
            return True
        with TemporaryDirectory(dir=checkpoints) as temporary:
            staging = Path(temporary)
            active = checkpoints / f"{span}.active.json"
            marker = staging / "active.json"
            marker.write_text(json.dumps({"operation": operation, "started_at": time(),
                                          "gpu": os.getenv("BOOKFORGE_GPU_INDEX")
                                          if provenance["tier"] == "advanced" else None}), encoding="utf-8")
            marker.replace(active)
            try:
                archive = staging / "model.zip"
                _run_mineru(checkpoints.parent, archive, span, tier=provenance["tier"], ocr=provenance["ocr"],
                            log_name=f"{checkpoints.name}/{span}.log", timeout=settings.ocr_batch_timeout_seconds)
                payload = read_document(archive, "mineru")
                if [page["page_idx"] for page in payload["pages"]] != list(range(first - 1, last)):
                    raise ValueError(f"OCR 页码不完整：{span}")
                payload["metadata"]["bookforge"] = provenance
                new_checkpoint = staging / "checkpoint.json"
                new_checkpoint.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                new_checkpoint.replace(checkpoint)
            finally:
                active.unlink(missing_ok=True)
        return True


def _fill_scan(checkpoints, ranges, provenance, operation, *, settings=SYSTEM, should_continue=None):
    while ranges:
        waiting = []
        for first, last in ranges:
            if should_continue and not should_continue():
                return
            if not _scan_batch(checkpoints, first, last, provenance, operation, settings=settings):
                waiting.append((first, last))
        ranges = waiting
        if ranges:
            sleep(1)


@QUEUE.task(name="bookforge.help_scan")
def help_scan(identifier, operation):
    directory = DATA / identifier

    def current_scan():
        with Session() as session:
            job = session.get(Job, identifier)
            if (job and job.operation == operation and job.status == "running"
                    and automatic_scan(job) and scan_mode(job) == "advanced"):
                return job
        return None

    with file_lock(directory / ".gpu-assist.lock", blocking=False, shared=True) as acquired:
        if not acquired or (job := current_scan()) is None:
            return
        settings = job_system_settings(job)
        plan = _scan_plan(directory, "advanced", job.parser == "ocr", job.source_sha256, job.page_ranges,
                          settings=settings, workers=job.payload.get("scan_workers", 1))
        _fill_scan(*plan, operation, settings=settings, should_continue=current_scan)


def _scan_sidecar(directory, *, mode, ocr, source_sha256, operation=None, page_ranges=None, settings=SYSTEM,
                  workers=1):
    checkpoints, ranges, provenance = _scan_plan(directory, mode, ocr, source_sha256, page_ranges, settings=settings,
                                                workers=workers)
    target = directory / f"{checkpoints.name.removesuffix('-batches')}.json"
    if mode == "advanced" and operation:
        helpers = int(os.getenv("BOOKFORGE_SCAN_HELPERS", "0"))
        remaining = sum(not (checkpoints / f"{first}-{last}.json").is_file() for first, last in ranges)
        for _ in range(min(helpers, max(0, remaining - 1))):
            try:
                help_scan.apply_async((directory.name, operation), queue=GPU_SCAN_QUEUE,
                                      retry=False, ignore_result=True,
                                      **_task_time_limits(settings.advanced_job_timeout_seconds))
            except Exception:
                LOGGER.warning("Could not dispatch another GPU for %s", directory.name, exc_info=True)
                break
    _fill_scan(checkpoints, ranges, provenance, operation, settings=settings)
    pages = []
    metadata = {}
    for first, last in ranges:
        payload = _read_batch(checkpoints / f"{first}-{last}.json", first, last, provenance)
        if payload is None:
            raise ValueError(f"OCR 检查点不完整：{first}-{last}")
        metadata = payload["metadata"]
        pages.extend(payload["pages"])
    with TemporaryDirectory(dir=directory) as temporary:
        staging = Path(temporary) / "ocr.json"
        staging.write_text(json.dumps({"metadata": metadata, "pages": pages}, ensure_ascii=False), encoding="utf-8")
        staging.replace(target)
    return target


def _perform(job):
    directory = job.directory
    layout = (LayoutSettings.model_validate(job.payload["layout"])
              if "layout" in job.payload else read_layout_settings())
    if job.action == "prepare":
        if digest_file(directory / "input.pdf") != job.source_sha256:
            raise ValueError("原始 PDF 校验失败")
        if automatic_scan(job):
            adapters = [("mineru", _scan_sidecar(directory, mode=scan_mode(job), ocr=job.parser == "ocr",
                                                source_sha256=job.source_sha256, operation=job.operation,
                                                page_ranges=job.page_ranges, settings=job_system_settings(job),
                                                workers=job.payload.get("scan_workers", 1)))]
        elif job.has_sidecar and job.parser in ENGINES:
            extension = job.payload["sidecar_extension"]
            adapters = [(job.parser, directory / f"parser{extension}")]
        else:
            raise ValueError("此项目的解析方式不可用，请重新进行 OCR 或上传解析结果。")
        book = prepare(directory / "input.pdf", directory, rights=job.rights, language=job.language,
                       title=job.title, adapters=adapters, prefer_ocr=job.parser == "ocr", preserve_table_images=True,
                       page_ranges=job.page_ranges, layout=layout)
        if job.revision:
            book = restore_reviewed_layout(directory, job.revision, book, layout=layout)
        return {"revision": book.revision, "pages": book.pdf_page_count, "export_key": None, "status": "review"}
    if job.action == "review":
        book = revise(directory, job.payload["revision"], job.payload["page"],
                      order=job.payload.get("order"), use_source_image=job.payload.get("use_source_image", False),
                      text_edit=job.payload.get("text_edit"), source_crops=job.payload.get("source_crops"),
                      excluded=job.payload.get("excluded"), page_source=job.payload.get("page_source"),
                      note_action=job.payload.get("note_action"), line_delete=job.payload.get("line_delete"),
                      manual=True, layout=layout)
        return {"revision": book.revision, "export_key": None, "status": "review"}
    if job.action == "undo":
        book = undo_change(directory, job.payload["revision"], job.payload["page"], job.payload["change"], layout=layout)
        return {"revision": book.revision, "export_key": None, "status": "review"}
    if job.action != "export":
        raise ValueError("此作业操作已不可用")
    result = export(directory, job.payload["revision"], EPUBCHECK, kindle=job.payload["kindle"],
                    layout=layout, author=job.payload.get("author", ""))
    return {"export_key": result.name, "status": "ready"}


@QUEUE.task(name="bookforge.run_job")
def run_job(identifier, operation):
    directory = DATA / identifier
    if not directory.is_dir():
        return
    with worker_lock(directory) as acquired:
        if not acquired:
            return
        with Session.begin() as session:
            job = session.get(Job, identifier, with_for_update=True)
            if not job or job.operation != operation or job.status not in ("queued", "running"):
                return
            job.status, job.pending, job.updated_at = "running", False, time()
        try:
            outcome = _perform(job)
        except Exception as error:
            LOGGER.exception("BookForge task error for %s", identifier)
            if isinstance(error, SoftTimeLimitExceeded):
                explain = "作业运行超过任务超时设置，请查看作业日志后重试。"
            else:
                explain = str(error) if isinstance(error, ValueError) else "处理失败，请查看作业日志后重试。"
            failure = directory / f"{operation}.log"
            failure.write_text(f"{type(error).__name__}: {error}\n", encoding="utf-8")
            outcome = {"status": "failed", "error": explain[:400]}
        with Session.begin() as session:
            job = session.get(Job, identifier, with_for_update=True)
            if job and job.operation == operation:
                for name, value in outcome.items():
                    setattr(job, name, value)
                job.updated_at = time()
