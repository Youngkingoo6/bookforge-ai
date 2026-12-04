"""PostgreSQL job state and per-job filesystem ownership."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time

from sqlalchemy import JSON, Boolean, Float, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from bookforge.layout_settings import LAYOUT, LayoutSettings

from .system_settings import SYSTEM, SystemSettings

DATA = Path(os.environ.get("BOOKFORGE_DATA", "bookforge-data")).resolve()
EPUBCHECK = Path(os.environ.get("BOOKFORGE_EPUBCHECK", ".tools/epubcheck-5.4.0/epubcheck.jar")).resolve()
BROKER = os.environ.get("BOOKFORGE_BROKER", "redis://127.0.0.1:16383/0")
DATABASE = os.environ.get("BOOKFORGE_DATABASE",
                          "postgresql+psycopg://bookforge:bookforge@127.0.0.1:15483/bookforge")
ENGINE = create_engine(DATABASE, pool_pre_ping=True)
Session = sessionmaker(bind=ENGINE, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "bookforge_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    rights: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(64))
    parser: Mapped[str] = mapped_column(String(12))
    has_sidecar: Mapped[bool] = mapped_column(Boolean, default=False)
    source_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    operation: Mapped[str] = mapped_column(String(36))
    action: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    pending: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[float] = mapped_column(Float, default=time)
    updated_at: Mapped[float] = mapped_column(Float, default=time)
    revision: Mapped[str | None] = mapped_column(String(64))
    export_key: Mapped[str | None] = mapped_column(String(64))
    pages: Mapped[int | None]
    error: Mapped[str | None] = mapped_column(Text)

    @property
    def directory(self):
        return DATA / self.id

    @property
    def page_ranges(self):
        return (self.payload or {}).get("page_ranges")


@contextmanager
def file_lock(path, *, blocking=True, shared=False):
    try:
        lock = path.open("a")
    except FileNotFoundError:
        yield False
        return
    with lock:
        try:
            mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(lock, mode | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


def worker_lock(directory, *, blocking=True):
    return file_lock(directory / ".worker.lock", blocking=blocking)


def _read_settings(name, defaults):
    try:
        return type(defaults).model_validate_json((DATA / name).read_bytes())
    except FileNotFoundError:
        return defaults


def _save_settings(name, settings):
    with TemporaryDirectory(dir=DATA) as directory:
        staged = Path(directory) / name
        staged.write_text(settings.model_dump_json(indent=2, exclude_defaults=True) + "\n", encoding="utf-8")
        staged.replace(DATA / staged.name)


def read_layout_settings() -> LayoutSettings:
    return _read_settings("layout-settings.json", LAYOUT)


def save_layout_settings(layout):
    _save_settings("layout-settings.json", layout)


def read_system_settings() -> SystemSettings:
    return _read_settings("system-settings.json", SYSTEM)


def save_system_settings(settings):
    _save_settings("system-settings.json", settings)


def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(ENGINE)
