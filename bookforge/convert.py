"""Restartable conversion and EPUBCheck-gated local publishing."""

from collections import Counter
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pymupdf as pdf

from .adapters import ENGINES, read_document
from .epub import write_epub
from .extract import _fallback, build_book, digest_file, inspect_pdf
from .ir import Book

EXTRACTOR_VERSION = "3"
EXPORTER_VERSION = "1"


def _key(*values):
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@contextmanager
def _lock(workspace):
    workspace.mkdir(parents=True, exist_ok=True)
    with (workspace / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _assets(book):
    return {block.asset.filename: block.asset.sha256 for page in book.pages
            for block in page.blocks if block.asset}


def _asset_location(workspace, revision, names):
    path = workspace / "revisions" / revision / "assets"
    for name in names:
        if not (path / name).is_file() or digest_file(path / name) != names[name]:
            raise ValueError(f"Invalid asset {name} inside revision {revision}")
    return path


def read_revision(workspace, revision):
    if not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError("Invalid revision")
    book = Book.model_validate_json((workspace / "revisions" / revision / "bookir.json").read_bytes())
    if book.revision != revision or digest_file(workspace / "source.pdf") != book.source_sha256:
        raise ValueError("Invalid BookIR or original PDF for revision")
    return book, _asset_location(workspace, revision, _assets(book))


def _report(book):
    reasons = [{"page": page.number, "block": block.id, "kind": block.kind, "reason": block.reason,
                "bbox": block.sources[0].bbox}
               for page in book.pages for block in page.blocks if block.reason]
    counts = Counter(block.kind for page in book.pages for block in page.blocks)
    return {"revision": book.revision, "source_sha256": book.source_sha256, "pages": len(book.pages),
            "outline_items": len(book.outline), "export_blocks": dict(counts),
            "proposal_count": sum(len(page.proposals) for page in book.pages), "fallbacks": reasons}


def _replace_directory(staging, target):
    if target.exists():
        target.rename(staging.parent / "replaced")
    staging.rename(target)


def prepare(source, workspace, *, rights, language="en", title=None, adapters=()):
    source, workspace = Path(source), Path(workspace)
    if (not rights.strip() or not all(ord(char) >= 32 for char in rights)
            or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language)):
        raise ValueError("A lawful-use declaration and BCP 47 language tag are required")
    source_hash = digest_file(source)
    sidecars = [(engine, Path(path)) for engine, path in adapters]
    if any(engine not in ENGINES for engine, _ in sidecars):
        raise ValueError("Unknown parser")
    fingerprints = [(engine, digest_file(path)) for engine, path in sidecars]
    label = title or source.stem
    revision = _key("extract", EXTRACTOR_VERSION, pdf.pymupdf_version, source_hash,
                    title, label, language, rights, fingerprints)
    with _lock(workspace):
        stored = workspace / "source.pdf"
        if not stored.exists():
            with TemporaryDirectory(dir=workspace) as tmp:
                copy = Path(tmp) / "source.pdf"
                shutil.copyfile(source, copy)
                if digest_file(copy) != source_hash:
                    raise ValueError("Source PDF changed during ingestion")
                with pdf.open(copy) as document:
                    inspect_pdf(document)
                copy.replace(stored)
        if digest_file(stored) != source_hash:
            raise ValueError("Workspace belongs to a different source PDF")
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        revisions = workspace / "revisions"
        revisions.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            candidates = []
            for (engine, path), (_, expected_hash) in zip(sidecars, fingerprints, strict=True):
                candidates.append((engine, read_document(path, engine)))
                if digest_file(path) != expected_hash:
                    raise ValueError(f"{engine} output changed during ingestion")
            book = build_book(stored, assets, revision=revision, source_hash=source_hash,
                              title=title, default_title=label, language=language, rights=rights,
                              candidates=candidates)
            keep = _assets(book)
            for asset in assets.iterdir():
                if asset.name not in keep:
                    asset.unlink()
            _json(directory / "bookir.json", book.model_dump(mode="json"))
            _json(directory / "quality.json", _report(book))
            _replace_directory(directory, revisions / revision)
        return book


def _run(command, log, timeout):
    with log.open("wb") as stream:
        subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=timeout)


def revise(workspace, parent, page_number, *, order=None, use_source_image=False):
    """Commit a source-preserving reading-order change or an explicit page fallback."""
    if (order is None) == (not use_source_image):
        raise ValueError("Select one review operation")
    workspace = Path(workspace)
    revision = _key("review", EXTRACTOR_VERSION, parent, page_number, order, use_source_image)
    with _lock(workspace):
        book, parent_assets = read_revision(workspace, parent)
        if not 1 <= page_number <= len(book.pages):
            raise ValueError("Review page is outside the document")
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        page = book.pages[page_number - 1]
        if order is not None and (len(order) != len(page.blocks) or
                                  set(order) != {block.id for block in page.blocks}):
            raise ValueError("Reading order must include every block on the page exactly once")
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            if use_source_image:
                with pdf.open(workspace / "source.pdf") as original:
                    page.blocks = _fallback(original[page_number - 1], assets, "review_source_image")
                for entry in book.outline:
                    if entry.source.page == page_number:
                        entry.target = page.blocks[0].id
            else:
                by_id = {block.id: block for block in page.blocks}
                page.blocks = [by_id[identifier] for identifier in order]
            book.parent_revision = parent
            book.revision = revision
            book = Book.model_validate(book.model_dump())
            for name in _assets(book):
                if not (assets / name).exists():
                    os.link(parent_assets / name, assets / name)
            _json(directory / "bookir.json", book.model_dump(mode="json"))
            _json(directory / "quality.json", _report(book))
            _json(directory / "review.json", {"parent": parent, "page": page_number, "order": order,
                                               "use_source_image": use_source_image})
            _replace_directory(directory, workspace / "revisions" / revision)
        return book


def export(workspace, revision, epubcheck, *, kindle=False):
    workspace, epubcheck = Path(workspace), Path(epubcheck).resolve()
    validator = digest_file(epubcheck)
    calibre_version = subprocess.check_output(["ebook-convert", "--version"]).splitlines()[0].decode() if kindle else ""
    key = _key("export", EXPORTER_VERSION, revision, validator, calibre_version, kindle)
    with _lock(workspace):
        book, assets = read_revision(workspace, revision)
        root = workspace / "exports"
        root.mkdir(exist_ok=True)
        target = root / key
        expected = {"book.epub", "epubcheck.txt"}
        if kindle:
            expected.update(("book.azw3", "calibre.txt"))
        try:
            manifest = json.loads((target / "manifest.json").read_text())
            if (manifest["revision"] == revision and set(manifest["files"]) == expected
                    and all(digest_file(target / name) == digest for name, digest in manifest["files"].items())):
                return target
        except (OSError, ValueError, KeyError, TypeError):
            pass
        diagnostics = workspace / "failures"
        diagnostics.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=workspace) as tmp:
            staging = Path(tmp) / "export"
            staging.mkdir()
            write_epub(book, assets, staging / "book.epub")
            try:
                _run(["java", "-jar", str(epubcheck), "--failonwarnings", str(staging / "book.epub")],
                     staging / "epubcheck.txt", 180)
                if kindle:
                    _run(["ebook-convert", str(staging / "book.epub"), str(staging / "book.azw3")],
                         staging / "calibre.txt", 300)
            except (OSError, subprocess.SubprocessError):
                for name in expected.intersection(("epubcheck.txt", "calibre.txt")):
                    if (staging / name).exists():
                        (staging / name).replace(diagnostics / f"{key}-{name}")
                raise
            _json(staging / "manifest.json", {"revision": revision, "validator_sha256": validator,
                 "calibre": calibre_version, "files": {name: digest_file(staging / name) for name in sorted(expected)}})
            _replace_directory(staging, target)
        return target
