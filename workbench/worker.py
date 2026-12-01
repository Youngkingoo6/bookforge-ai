"""Durable dispatch and replayable conversion tasks."""

import logging
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import time
from uuid import uuid4

from celery import Celery
from celery.signals import worker_process_init
from sqlalchemy import or_, select

from bookforge.convert import export, prepare, revise
from bookforge.extract import digest_file

from .storage import BROKER, DATA, ENGINE, EPUBCHECK, Job, Session, worker_lock

LOGGER = logging.getLogger(__name__)
QUEUE = Celery("bookforge", broker=BROKER)
QUEUE.conf.update(task_acks_late=True, task_reject_on_worker_lost=True, task_ignore_result=True,
                  worker_prefetch_multiplier=1, broker_connection_retry_on_startup=True,
                  broker_transport_options={"visibility_timeout": 3600},
                  task_time_limit=1800, task_default_queue="bookforge",
                  task_serializer="json", accept_content=["json"])


@worker_process_init.connect
def clean_inherited_connections(**kwargs):
    ENGINE.dispose(close=False)


def schedule(job, action, payload):
    job.operation = str(uuid4())
    job.status = "queued"
    job.pending = True
    job.action = action
    job.payload = payload
    job.error = None
    job.updated_at = time()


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
                    job.pending = True
            try:
                run_job.apply_async((job.id, job.operation), task_id=job.operation,
                                    retry=False, ignore_result=True)
            except Exception:
                job.pending = True
                LOGGER.warning("BookForge broker unavailable", exc_info=True)
                break
            job.pending = False
            job.updated_at = time()


def _mineru_sidecar(directory):
    target = directory / "automatic-mineru.zip"
    if target.is_file():
        return target
    command = os.environ.get("BOOKFORGE_MINERU_BIN")
    if not command:
        raise ValueError("本机 MinerU 未配置。可在上传时提供已生成的 MinerU 结果。")
    with TemporaryDirectory(dir=directory) as temporary:
        staging = Path(temporary) / "model.zip"
        with (directory / "mineru.log").open("wb") as stream:
            subprocess.run([command, "parse", str(directory / "input.pdf"), "--tier", "basic", "--pages", "all",
                            "--format", "zip", "-o", str(staging)], check=True, timeout=1200,
                           stdout=stream, stderr=subprocess.STDOUT,
                           env={**os.environ, "MINERU_MODEL_SMALL_BACKEND": "onnx",
                                "MINERU_MODEL_ONNX_DEVICE": "cpu", "MINERU_MODEL_SOURCE": "local",
                                "MINERU_TELEMETRY_DISABLED": "1", "MINERU_INTRA_OP_NUM_THREADS": "4",
                                "MINERU_PDF_RENDER_THREADS": "4", "OMP_NUM_THREADS": "4",
                                "OPENBLAS_NUM_THREADS": "4"})
        staging.replace(target)
    return target


def _perform(job):
    directory = job.directory
    if job.action == "prepare":
        adapters = []
        if digest_file(directory / "input.pdf") != job.source_sha256:
            raise ValueError("原始 PDF 校验失败")
        if job.has_sidecar:
            extension = job.payload["sidecar_extension"]
            adapters = [(job.parser, directory / f"parser{extension}")]
        elif job.parser == "mineru":
            adapters = [(job.parser, _mineru_sidecar(directory))]
        book = prepare(directory / "input.pdf", directory, rights=job.rights, language=job.language,
                       title=job.title, adapters=adapters)
        return {"revision": book.revision, "pages": len(book.pages), "export_key": None, "status": "review"}
    if job.action == "review":
        book = revise(directory, job.payload["revision"], job.payload["page"],
                      order=job.payload.get("order"), use_source_image=job.payload.get("use_source_image", False))
        return {"revision": book.revision, "export_key": None, "status": "review"}
    result = export(directory, job.payload["revision"], EPUBCHECK, kindle=job.payload["kindle"])
    return {"export_key": result.name, "status": "ready"}


@QUEUE.task(name="bookforge.run_job")
def run_job(identifier, operation):
    directory = DATA / identifier
    if not directory.is_dir():
        return
    with worker_lock(directory):
        with Session.begin() as session:
            job = session.get(Job, identifier, with_for_update=True)
            if not job or job.operation != operation or job.status not in ("queued", "running"):
                return
            job.status, job.pending, job.updated_at = "running", False, time()
        try:
            outcome = _perform(job)
        except Exception as error:
            LOGGER.exception("BookForge task error for %s", identifier)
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
