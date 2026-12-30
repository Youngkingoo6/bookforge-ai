"""Read-only OCR diagnostics, always bound to one page of the active revision."""

from zipfile import BadZipFile

from bookforge.adapters import import_proposals, read_document, unreadable_ocr_text


def needs_review(block):
    return block.reason == "ocr_region_needs_review" or (
        block.kind == "page" and block.reason not in {"illustrated_cover_preserved", "review_source_image"})


def recognition_issues(page):
    # An image without text or a missing confidence score is normal.
    for index, proposal in enumerate(page.proposals):
        if proposal.kind in ("image", "chart", "figure", "picture", "vector"):
            continue
        if unreadable_ocr_text(proposal.text):
            yield {"index": index, "reason": "模型报告未读出文字" if proposal.text.strip() else "无识别文字"}


def _one_page(engine, data, number):
    index = number - 1
    if engine == "mineru":
        record, = [p for p in data["pages"] if p["page_idx"] == index]
        return record, {"metadata": data["metadata"], "pages": [record]}
    if engine == "marker":
        record = data["children"][index]
        return record, {**data, "children": [record]}
    pages = data if isinstance(data, list) else [data]
    record, = [p for i, p in enumerate(pages)
               if (p["page_index"] if p.get("page_index") is not None else i) == index]
    return record, [{**record, "page_index": 0, "version": pages[0].get("version", "unreported")}]


def raw_recognition(job, book, page):
    """Never present data from a later rescan as the current revision's OCR."""
    engine = "mineru" if job.parser == "ocr" else job.parser
    if job.has_sidecar:
        paths = [job.directory / "parser.json"]
        if engine == "mineru":
            paths.append(job.directory / "parser.zip")
    else:
        suffix = "ocr" if job.parser == "ocr" else "mineru"
        mode = job.payload.get("scan_mode", "basic")
        paths = [job.directory / f"{mode}-{suffix}.json"] if mode in ("basic", "advanced") else []
    for path in paths:
        if not path.is_file():
            continue
        try:
            data = read_document(path, engine)
            if not job.has_sidecar and data["metadata"]["bookforge"]["source_sha256"] != book.source_sha256:
                continue
            record, partial = _one_page(engine, data, page.number)
            # Compare the same normalized proposals used by the original adapter.
            # Marker and PaddleOCR derive the page index from the result array.
            number = page.number if engine == "mineru" else 1
            sizes = [(page.width, page.height)] * number
            proposals = import_proposals(engine, partial, sizes, include_captions=job.parser == "ocr")[number]
            for item in proposals:
                item.source.page = page.number
            if proposals == page.proposals:
                return {"engine": engine, "revision": book.revision, "page": page.number, "raw": record}
        except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, BadZipFile):
            continue
    return {"engine": engine, "revision": book.revision, "page": page.number, "raw": None}
