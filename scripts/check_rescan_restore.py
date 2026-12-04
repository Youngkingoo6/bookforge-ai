"""Replay a published project's OCR checkpoints in an isolated work directory."""

import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile

from bookforge.convert import export, read_revision
from bookforge.epub import page_xhtml
from bookforge.layout_settings import LayoutSettings
from bookforge.review import latest_manual_changes, review_chain
from workbench.storage import DATA, EPUBCHECK, Job, Session
from workbench.worker import _perform, _read_batch, _scan_plan, job_system_settings, scan_mode, schedule


def verify(identifier):
    with Session() as db:
        job = db.get(Job, identifier)
        if job is None or job.status != "ready" or not job.export_key:
            raise ValueError("需要一个已正式导出的项目")
    source = job.directory
    previous, _ = read_revision(source, job.revision)
    history = review_chain(source, job.revision)
    mode = scan_mode(job)
    with TemporaryDirectory(dir=DATA, prefix=".verify-rescan-") as tmp:
        directory = Path(tmp)
        for name in ("input.pdf", "source.pdf"):
            os.link(source / name, directory / name)
        batch_name = f"{mode}-ocr-batches"
        shutil.copytree(source / batch_name, directory / batch_name, copy_function=os.link,
                        ignore=shutil.ignore_patterns("*.lock", "*.log", "*.active.json"))
        for revision in {job.revision, *(r["parent"] for r in history)}:
            shutil.copytree(source / "revisions" / revision, directory / "revisions" / revision, copy_function=os.link)

        clone = SimpleNamespace(directory=directory, revision=job.revision, title=job.title, rights=job.rights,
                                language=job.language, source_sha256=job.source_sha256, page_ranges=job.page_ranges,
                                parser="ocr", has_sidecar=False, payload=job.payload)
        schedule(clone, "prepare", {"scan_mode": mode})
        batches, ranges, origin = _scan_plan(directory, mode, True, job.source_sha256, job.page_ranges,
                                             settings=job_system_settings(clone), workers=clone.payload.get("scan_workers", 1))
        for first, last in ranges:
            if _read_batch(batches / f"{first}-{last}.json", first, last, origin) is None:
                raise ValueError(f"缺少有效的 OCR 检查点：{first}–{last}")
        layout = LayoutSettings.model_validate(clone.payload["layout"])
        rebuilt, _ = read_revision(directory, _perform(clone)["revision"])
        for before, after in zip(previous.pages, rebuilt.pages, strict=True):
            assert before.number == after.number and before.excluded == after.excluded
            assert page_xhtml(previous, before, layout=layout) == page_xhtml(rebuilt, after, layout=layout), before.number
        assert rebuilt.outline == previous.outline
        assert list(latest_manual_changes(review_chain(directory, rebuilt.revision))) == list(latest_manual_changes(history))
        bundle = export(directory, rebuilt.revision, EPUBCHECK, layout=layout)
        with ZipFile(bundle / "book.epub") as result, ZipFile(source / "exports" / job.export_key / "book.epub") as prior:
            names = set(result.namelist())
            assert names == set(prior.namelist())
            resources = [name for name in names if name.endswith((".xhtml", ".css")) or name.startswith("EPUB/assets/")]
            for name in resources:
                assert result.read(name) == prior.read(name), name
        clone.revision = rebuilt.revision
        assert _perform(clone)["revision"] == rebuilt.revision
        return {"original": job.revision, "restored": rebuilt.revision, "ocr_batches": len(ranges),
                "pages": len(rebuilt.pages), "toc": len(rebuilt.outline), "identical_epub_resources": len(resources),
                "repeated_scan_stable": True, "epubcheck": (bundle / "epubcheck.txt").read_text().strip()}


if __name__ == "__main__":
    print(json.dumps(verify(sys.argv[1]), indent=2, ensure_ascii=False))
