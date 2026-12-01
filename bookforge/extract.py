"""Extract verified native content and preserve uncertain areas as PDF renders."""

from collections import defaultdict
from hashlib import file_digest, sha256
from pathlib import Path
import re

import pymupdf as pdf

from .adapters import import_proposals
from .ir import Asset, Block, Book, OutlineEntry, Page, SourceRef

VISIBLE_TEXT = pdf.TEXTFLAGS_DICT & ~(pdf.TEXT_PRESERVE_IMAGES | pdf.TEXT_CID_FOR_UNKNOWN_UNICODE)
ALLOWED_TEXT = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
UNRELIABLE = re.compile(r"[\ufffd\ue000-\uf8ff]|\(cid:\d+\)")


def digest_file(path: Path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _source(page, rect, xref=None):
    return SourceRef(page=page.number + 1, bbox=tuple(rect), object_ref=xref)


def _image(page, rect, assets, *, dpi=144, original=None, vector=False, xref=None):
    source = _source(page, rect, xref)
    if original is not None:
        payload, media = original
        asset = Asset(sha256=sha256(payload).hexdigest(), media_type=media, source=source, method="original")
    elif vector:
        with pdf.open() as clip:
            clip.new_page(width=rect.width, height=rect.height).show_pdf_page(
                pdf.Rect(0, 0, rect.width, rect.height), page.parent, page.number, clip=rect
            )
            payload = clip[0].get_svg_image(text_as_path=True).encode()
        asset = Asset(sha256=sha256(payload).hexdigest(), media_type="image/svg+xml",
                      source=source, method="vector")
    else:
        payload = page.get_pixmap(clip=rect, dpi=dpi, colorspace=pdf.csRGB, alpha=False).tobytes("png")
        asset = Asset(sha256=sha256(payload).hexdigest(), media_type="image/png",
                      source=source, method="render", dpi=dpi)
    (assets / asset.filename).write_bytes(payload)
    return asset


def _fallback(page, assets, reason):
    asset = _image(page, page.rect, assets)
    return [Block(id=f"p{page.number + 1}-1", kind="page", sources=[asset.source], asset=asset, reason=reason)]


def _padded(rect, page):
    return (pdf.Rect(rect.x0 - 1.5, rect.y0 - 1.5, rect.x1 + 1.5, rect.y1 + 1.5) & page.rect)


def _overlap(a, b):
    common = a & b
    return common.width > 0.75 and common.height > 0.75


def _reading_order(parts):
    """Use top-down order in a column and left-to-right order across clear columns."""
    by_y = sorted(parts, key=lambda part: (part[0].y0, part[0].x0))
    native = [rect for rect, block in by_y if block["kind"] == "text"]
    pairs = [(left, right) for index, a in enumerate(native) for b in native[index + 1:]
             if min(a.y1, b.y1) - max(a.y0, b.y0) > 3
             for left, right in [sorted((a, b), key=lambda rect: rect.x0)] if right.x0 - left.x1 > 8]
    # A single pair of side-by-side text lines is a row, not evidence of two columns.
    if min(len({round(pair[side].y0) for pair in pairs}) for side in (0, 1)) < 2:
        return by_y
    low = max(left.x1 for left, _ in pairs)
    high = min(right.x0 for _, right in pairs)
    if high - low <= 8:
        return None
    split = (low + high) / 2
    ordered, left, right = [], [], []
    for rect, block in by_y:
        pair = (rect, block)
        if rect.x1 <= split:
            left.append(pair)
        elif rect.x0 >= split:
            right.append(pair)
        else:
            if any(item.y1 > rect.y0 + 3 for item, _ in left + right):
                return None
            ordered.extend(left + right + [pair])
            left, right = [], []
    return ordered + left + right


def _native_text(page):
    chunks = []
    for block in page.get_text("dict", flags=VISIBLE_TEXT)["blocks"]:
        for line in block["lines"]:
            value = "".join(span["text"] for span in line["spans"])
            if not value.strip():
                continue
            bounds = pdf.Rect(line["bbox"])
            if tuple(line["dir"]) != (1.0, 0.0) or UNRELIABLE.search(value) or ALLOWED_TEXT.search(value):
                return None
            if not page.rect.contains(bounds):
                return None
            superscript = any(span["flags"] & pdf.TEXT_FONT_SUPERSCRIPT for span in line["spans"])
            chunks.append((bounds, value, max(span["size"] for span in line["spans"]), block["number"], superscript))
    return chunks


def _region_parts(page, texts, regions, assets):
    remaining = []
    for rect, value, size, group, superscript in texts:
        owners = [other for other, _ in regions if _overlap(other, rect)]
        if len(owners) > 1 or (owners and not owners[0].contains(rect)):
            return None
        if not owners:
            remaining.append((rect, value, size, group, superscript))
    parts = []
    for rect, settings in regions:
        kind, cells, reason = settings
        if cells is not None:
            parts.append((rect, {"kind": kind, "sources": [_source(page, rect)], "cells": cells}))
            continue
        asset = _image(page, rect, assets, dpi=216)
        parts.append((rect, {"kind": kind, "sources": [asset.source], "asset": asset, "reason": reason}))
    return remaining, parts


def _tables(page, drawings, texts):
    if not drawings:
        return []
    result = []
    for table in page.find_tables().tables:
        rect = _padded(pdf.Rect(table.bbox), page)
        cells = table.extract()
        all_cells = [bounds for row in table.rows for bounds in row.cells]
        assigned = [sum(pdf.Rect(bounds).contains(line) for bounds in all_cells if bounds is not None)
                    for line, *_ in texts if _overlap(line, rect)]
        if not assigned:
            continue
        exact_grid = (all_cells and all(bounds is not None for bounds in all_cells)
                      and all(n == 1 for n in assigned)
                      and not any(superscript and _overlap(line, rect) for line, _, _, _, superscript in texts))
        if exact_grid and all(all(isinstance(cell, str) for cell in row) for row in cells):
            # Verify the independently recovered cells include every native character in the region.
            printed = sorted("".join(value.split()) for line, value, *_ in texts if rect.contains(line))
            extracted = sorted("".join(line.split()) for row in cells for cell in row
                               for line in cell.splitlines() if line.strip())
            if printed == extracted:
                result.append((rect, ("table", cells, None)))
                continue
        result.append((rect, ("table", None, "table_grid_unverified")))
    return result


def _safe_regions(page, texts, proposed, tables):
    regions = list(tables)
    for proposal in proposed:
        if proposal.kind not in ("formula", "table"):
            continue
        rect = _padded(pdf.Rect(proposal.source.bbox), page)
        overlapping = [i for i, (current, _) in enumerate(regions) if _overlap(rect, current)]
        if overlapping:
            if proposal.kind == "formula":
                for index in overlapping:
                    current, (kind, cells, _) = regions[index]
                    if kind == "table" and cells is not None:
                        regions[index] = (current, ("table", None, "table_contains_unverified_formula"))
            continue
        # Expand only across associated native glyphs so the remaining text never cuts a line.
        for line, *_ in texts:
            if _overlap(rect, line):
                rect |= line
        if any(_overlap(rect, current) for current, _ in regions):
            return None
        regions.append((rect, (proposal.kind, None, f"{proposal.kind}_proposal_preserved_as_image")))
    return regions


def _extract_image(page, item, rect, assets):
    xref = item["xref"]
    if xref:
        raw = page.parent.extract_image(xref)
        a, b, c, d, *_ = item["transform"]
        if raw and not raw["smask"] and not b and not c and a > 0 and d > 0 and raw["ext"] in ("png", "jpeg"):
            media = "image/jpeg" if raw["ext"] == "jpeg" else "image/png"
            return _image(page, rect, assets, original=(raw["image"], media), xref=xref)
    return _image(page, rect, assets, xref=xref or None)


def _page_blocks(page, assets, proposals, headings):
    if page.rotation or page.first_annot or page.first_widget:
        return _fallback(page, assets, "page_has_rotation_annotations_or_widgets")
    texts = _native_text(page)
    if texts is None:
        return _fallback(page, assets, "native_text_is_unreliable")
    if not texts:
        return _fallback(page, assets, "page_has_no_native_text")
    drawings = page.get_drawings()
    regions = _safe_regions(page, texts, proposals, _tables(page, drawings, texts))
    if regions is None:
        return _fallback(page, assets, "unresolved_region_overlap")
    partition = _region_parts(page, texts, regions, assets)
    if partition is None:
        return _fallback(page, assets, "region_splits_native_text")
    remaining, parts = partition
    for rect, value, size, group, superscript in remaining:
        if superscript:
            asset = _image(page, rect, assets, dpi=216)
            parts.append((rect, {"kind": "formula", "sources": [asset.source], "asset": asset,
                                 "reason": "native_superscript_preserved_as_image"}))
            continue
        heading = " ".join(value.split()).casefold() in headings or size >= 18
        parts.append((rect, {"kind": "heading" if heading else "text", "sources": [_source(page, rect)],
                             "text": value, "group": None if heading else group}))
    for item in page.get_image_info(xrefs=True):
        rect = pdf.Rect(item["bbox"])
        if not page.rect.contains(rect):
            return _fallback(page, assets, "image_crosses_page_boundary")
        if any(other.contains(rect) and block["kind"] in ("table", "formula") and "asset" in block
               for other, block in parts):
            continue
        if any(_overlap(rect, other) for other, _ in parts):
            return _fallback(page, assets, "image_overlaps_other_content")
        asset = _extract_image(page, item, rect, assets)
        parts.append((rect, {"kind": "image", "sources": [asset.source], "asset": asset}))
    isolated = [drawing for drawing in drawings if not any(rect.contains(drawing["rect"]) for rect, _ in regions)]
    for cluster in page.cluster_drawings(drawings=isolated):
        rect = _padded(cluster, page)
        if any(_overlap(rect, other) for other, _ in parts):
            return _fallback(page, assets, "vector_art_overlaps_other_content")
        if not rect.is_empty:
            asset = _image(page, rect, assets, vector=True)
            parts.append((rect, {"kind": "vector", "sources": [asset.source], "asset": asset}))
    if any(_overlap(a, b) for i, (a, _) in enumerate(parts) for b, _ in parts[i + 1:]):
        return _fallback(page, assets, "native_blocks_overlap")
    ordered = _reading_order(parts)
    if not ordered:
        return _fallback(page, assets, "reading_order_is_uncertain")
    grouped = []
    previous_group = None
    previous_rect = None
    for rect, block in ordered:
        group = block.pop("group", None)
        if (group is not None and group == previous_group and previous_rect is not None
                and rect.y0 > previous_rect.y0 + 2
                and min(rect.x1, previous_rect.x1) > max(rect.x0, previous_rect.x0)):
            grouped[-1]["sources"].extend(block["sources"])
            grouped[-1]["text"] += "\n" + block["text"]
        else:
            grouped.append(block)
        previous_group = group
        previous_rect = rect
    return [Block(id=f"p{page.number + 1}-{i}", **block) for i, block in enumerate(grouped, 1)]


def _clean(value):
    return ALLOWED_TEXT.sub("", value).strip()


def inspect_pdf(document):
    if not document.is_pdf or document.page_count < 1:
        raise ValueError("A readable PDF is required")
    if (document.needs_pass or document.is_encrypted or (document.metadata or {}).get("encryption")
            or not document.permissions & pdf.PDF_PERM_COPY):
        raise ValueError("Encrypted or copy-restricted PDFs are unsupported")


def build_book(path, assets, *, revision, source_hash, title, default_title, language, rights, candidates):
    with pdf.open(path) as document:
        inspect_pdf(document)
        sizes = [(page.rect.width, page.rect.height) for page in document]
        proposals = defaultdict(list)
        for engine, data in candidates:
            for number, items in import_proposals(engine, data, sizes).items():
                proposals[number].extend(items)

        toc = [(level, _clean(label), number) for level, label, number in document.get_toc()
               if 1 <= number <= len(sizes) and _clean(label)]
        headings = defaultdict(set)
        for _, label, number in toc:
            headings[number].add(" ".join(label.split()).casefold())

        pages = []
        for page in document:
            number = page.number + 1
            if page.rotation:
                # Imported model pages use an engine-specific rotated coordinate frame.
                proposals[number].clear()
            blocks = _page_blocks(page, assets, proposals[number], headings[number])
            pages.append(Page(number=number, width=page.rect.width, height=page.rect.height,
                              rotation=page.rotation, blocks=blocks, proposals=proposals[number]))

        outline = []
        for level, label, number in toc:
            blocks = pages[number - 1].blocks
            match = next((block for block in blocks if block.text and
                          " ".join(block.text.split()).casefold() == " ".join(label.split()).casefold()), blocks[0])
            outline.append(OutlineEntry(level=level, title=label, source=match.sources[0], target=match.id))
        metadata = document.metadata or {}
        return Book(revision=revision, source_sha256=source_hash, pages=pages, outline=outline,
                    title=_clean(title or metadata.get("title") or default_title) or "Untitled",
                    language=language, rights=_clean(rights))
