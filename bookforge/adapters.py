"""Import region proposals from independently versioned document parsers."""

import json
import re
from pathlib import Path
from zipfile import ZipFile

from .ir import Proposal, SourceRef

ENGINES = ("mineru", "marker", "paddleocr")
REGION_TYPES = {"equation": "formula", "formula": "formula", "inf_formula": "formula",
                "interline_equation": "formula", "table": "table", "tablegroup": "table"}

NO_TEXT_LINE = re.compile(r"no\s+text|\[\s*no\s+text\s*\]", re.I)
NO_TEXT_REPORT = re.compile(
    r"(?:the|this) image (?:contains|has) no (?:(?:discernible|readable|legible|visible) )?"
    r"text(?: or characters)?[.!]?"
    r"\s+.*?\bno OCR output (?:can|could) be (?:generated|produced)(?: from (?:this|the) image)?[.!]?",
    re.IGNORECASE,
)


def ocr_reports_no_text(text):
    return NO_TEXT_REPORT.fullmatch(" ".join(text.split())) is not None


def unreadable_ocr_text(text):
    # Some engines report a missing transcription as a standalone line in a larger box.
    if not text.strip() or any(NO_TEXT_LINE.fullmatch(line.strip()) for line in text.splitlines()):
        return True
    return ocr_reports_no_text(text)


def read_document(path: Path, engine: str):
    if engine == "mineru" and path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            member = archive.getinfo("structured_content.json")
            if member.file_size > 128 * 1024 * 1024:
                raise ValueError("MinerU structured content exceeds 128 MiB")
            with archive.open(member) as source:
                return json.load(source)
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def _box(bounds, width, height, scale_x, scale_y):
    x0, y0, x1, y1 = bounds
    return (max(0.0, x0 * scale_x), max(0.0, y0 * scale_y),
            min(width, x1 * scale_x), min(height, y1 * scale_y))


def import_proposals(engine, data, sizes, *, include_captions=False):
    if engine == "mineru":
        version = data["metadata"]["producer"]["version"]
        pages = [(p["page_idx"] + 1, p["blocks"], (1, 1)) for p in data["pages"]]
        keys = ("type", "bbox", "content", "score")
    elif engine == "marker":
        version = data.get("version", "2.2.1")
        pages = [(i, p["children"], p["bbox"][2:]) for i, p in enumerate(data["children"], 1)]
        keys = ("block_type", "bbox", "html", "score")
    elif engine == "paddleocr":
        # PP-StructureV3 page JSON exposes pixel dimensions and block_bbox.
        items = data if isinstance(data, list) else [data]
        version = items[0].get("version", "unreported") if items else "unreported"
        pages = [((p.get("page_index") if p.get("page_index") is not None else i) + 1,
                  p["parsing_res_list"], (p["width"], p["height"])) for i, p in enumerate(items)]
        keys = ("block_label", "block_bbox", "block_content", "block_score")
    else:
        raise ValueError(f"Unsupported parser {engine}")

    result = {}
    for number, blocks, (source_width, source_height) in pages:
        if number in result or not 1 <= number <= len(sizes) or min(source_width, source_height) <= 0:
            raise ValueError(f"Invalid {engine} page coordinates at page {number}")
        width, height = sizes[number - 1]
        if engine == "mineru" and include_captions:
            blocks = [item for block in blocks for item in (
                block, *({"type": role, "bbox": child.get("bbox"), "content": child.get("content")}
                         for role in ("captions", "footnotes") for child in (block.get(role) or ())
                         if isinstance(child, dict)),
            )]
        for block in blocks:
            kind, bounds, text, score = (block.get(key) for key in keys)
            if not kind or not bounds:
                continue
            bbox = _box(bounds, width, height, width / source_width, height / source_height)
            if bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
                continue
            result.setdefault(number, []).append(Proposal(
                engine=engine, version=version, kind=REGION_TYPES.get(kind.lower(), kind.lower()),
                source=SourceRef(page=number, bbox=bbox),
                text=text if isinstance(text, str) else "",
                confidence=score if isinstance(score, (float, int)) and 0 <= score <= 1 else None,
            ))
        result.setdefault(number, [])
    return result
