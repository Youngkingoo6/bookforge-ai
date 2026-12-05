"""Extract verified native content and preserve uncertain areas as PDF renders."""

from collections import defaultdict
from statistics import median
from hashlib import file_digest, sha256
from itertools import accumulate
from pathlib import Path
import re

import pymupdf as pdf

from . import layout_settings as settings
from .adapters import import_proposals, unreadable_ocr_text
from .geometry import SOURCE_CROP_PADDING, article_icon_matches, article_label
from .ir import Asset, Block, Book, OutlineEntry, Page, SourceRef
from .list_markers import format_exercise_blanks, format_list_markers
from .notes import PAGE_FOOTNOTE_TYPES
from .scan_layout import PAGE_REFERENCE, page_structure

VISIBLE_TEXT = pdf.TEXTFLAGS_DICT & ~(pdf.TEXT_PRESERVE_IMAGES | pdf.TEXT_CID_FOR_UNKNOWN_UNICODE)
ALLOWED_TEXT = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
UNRELIABLE = re.compile(r"[\ufffd\ue000-\uf8ff]|\(cid:\d+\)")
OCR_TEXT = {"text", "doc_title", "paragraph_title", "header", "footer", "page_number", "captions",
            "footnotes", "footnote", "list", "reference", "quote", "aside_text", "page_footnote", "ref_text", "index"}
OCR_GRAPHICS = {"chart": "image", "image": "image", "table": "table", "formula": "formula"}
DIAGRAM_INK = bytes(int(level < 180) for level in range(256))
DIAGRAM_PAPER = bytes(int(level >= 218) for level in range(256))
DIAGRAM_INK_RUN = re.compile(rb"\x01+")
OCR_MARKUP = re.compile(r"(?<!\\)\$[^$\n]+\$|\\[([]|</?[a-zA-Z][^>]*>")
OCR_MATH_OPERAND = r"(?:[A-Z]{1,4}|[a-z]|[0-9]+(?:\.[0-9]+)?)"
OCR_SIMPLE_MATH = re.compile(
    rf"(?<!\\)\$\s*({OCR_MATH_OPERAND})\s*(\\times|[=<>+/-])\s*({OCR_MATH_OPERAND})\s*\$"
)
OCR_PAREN_MATH = re.compile(
    rf"(?<!\\)\$\s*\(\s*({OCR_MATH_OPERAND}(?:\s*(?:\\times|[=<>+/-])\s*{OCR_MATH_OPERAND})?)\s*\)\s*\$"
)
OCR_SIMPLE_SUBSCRIPT = re.compile(
    r"(?<!\\)\$\s*([A-Z]{1,4}|[a-z])\s*_\s*(?:\{\s*([0-9]+)\s*\}|([0-9]))\s*([,，。;；:：?？!！]?)\s*\$"
)
SUBSCRIPT_DIGITS = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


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
    padding = SOURCE_CROP_PADDING
    return pdf.Rect(rect.x0 - padding, rect.y0 - padding, rect.x1 + padding, rect.y1 + padding) & page.rect


def _overlap(a, b):
    common = a & b
    return common.width > 0.75 and common.height > 0.75


def _reading_order(parts, width, height, layout):
    """Use top-down order in a column and left-to-right order across clear columns."""
    by_y = sorted(parts, key=lambda part: (part[0].y0, part[0].x0))
    native = [rect for rect, block in by_y if block["kind"] == "text"]
    vertical_overlap = layout.native_row_overlap * height
    gutter = layout.native_column_gutter * width
    pairs = [(left, right) for index, a in enumerate(native) for b in native[index + 1:]
             if min(a.y1, b.y1) - max(a.y0, b.y0) > vertical_overlap
             for left, right in [sorted((a, b), key=lambda rect: rect.x0)] if right.x0 - left.x1 > gutter]
    # A single pair of side-by-side text lines is a row, not evidence of two columns.
    if min(len({round(pair[side].y0 / height, 3) for pair in pairs}) for side in (0, 1)) < 2:
        return by_y
    low = max(left.x1 for left, _ in pairs)
    high = min(right.x0 for _, right in pairs)
    if high - low <= gutter:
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
            if any(item.y1 > rect.y0 + vertical_overlap for item, _ in left + right):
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


def _tables(page, drawings, texts, *, preserve_images=False):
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
        if preserve_images:
            result.append((rect, ("table", None, "table_preserved_as_source_image")))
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


def _scan_indent(raster, bounds, page):
    scale = raster.width / page.rect.width
    x0, y0, x1, y1 = (round(value * scale) for value in bounds)
    samples = raster.samples_mv
    starts = []
    run = []
    for y in range(max(0, y0), min(raster.height, y1)):
        row = samples[y * raster.stride + x0:y * raster.stride + min(x1, raster.width)]
        ink = [i for i, value in enumerate(row) if value < settings.SCAN_INDENT_INK_THRESHOLD]
        if len(ink) >= settings.SCAN_INDENT_MIN_INK_PIXELS:
            run.append((y, ink[0]))
        elif run:
            if len(run) >= settings.SCAN_INDENT_MIN_RUN_HEIGHT:
                starts.append((run[0][0], run[-1][0], median(x for _, x in run)))
            run = []
    if len(run) >= settings.SCAN_INDENT_MIN_RUN_HEIGHT:
        starts.append((run[0][0], run[-1][0], median(x for _, x in run)))
    if len(starts) < 2:
        return None
    first = starts[0]
    typical_height = median(bottom - top + 1 for top, bottom, _ in starts)
    rest = [start for _, _, start in starts[1:]]
    delta = first[2] - median(rest)
    if (typical_height >= settings.SCAN_INDENT_MIN_LINE_HEIGHT
            and typical_height * settings.SCAN_INDENT_MIN_SHIFT <= delta <= typical_height * settings.SCAN_INDENT_MAX_SHIFT):
        return round(delta / typical_height * settings.SCAN_INDENT_EM_FACTOR, 1)
    return None


def scan_text(proposal, page_width, *, source_page=None):
    if proposal.kind not in OCR_TEXT or unreadable_ocr_text(proposal.text):
        return None
    value = _clean(proposal.text)
    value = re.sub(r"(?<!\\)\$\^\{([①-⑳])\}\$", r"\1", value)
    value = OCR_PAREN_MATH.sub(lambda m: "(" + m[1].replace(r"\times", "×") + ")", value)
    value = OCR_SIMPLE_MATH.sub(
        lambda m: f"{m[1]} {'×' if m[2] == r'\times' else m[2]} {m[3]}", value
    )
    value = OCR_SIMPLE_SUBSCRIPT.sub(lambda m: m[1] + (m[2] or m[3]).translate(SUBSCRIPT_DIGITS) + m[4], value)
    if (not value or UNRELIABLE.search(value) or OCR_MARKUP.search(value)
            or ALLOWED_TEXT.search(proposal.text) or proposal.confidence is not None and proposal.confidence < .85):
        return None
    if proposal.kind == "index":
        x0, _, x1, _ = proposal.source.bbox
        lines = value.splitlines()
        if x1 - x0 > page_width * .48 or not all(line.startswith("- ") for line in lines):
            return None
        value = "\n".join(line[2:].strip() for line in lines)
    if proposal.kind in {"footnotes", "footnote", "page_footnote"}:
        value = re.sub(r"^\\(?=\*)", "", value)
    if source_page is not None and proposal.kind in ("text", "list"):
        value = format_list_markers(value, source_page, proposal.source.bbox)
        if r"\_" in value:
            value = format_exercise_blanks(value, source_page, proposal.source.bbox)
    return value if value.strip() else None


def omit_solid_ocr_region(page, rect, layout):
    if layout.unreadable_region != "omit_solid":
        return False
    raster = page.get_pixmap(clip=rect, dpi=216, colorspace=pdf.csRGB, alpha=False)
    return raster.width > 0 and raster.height > 0 and raster.is_unicolor


def ocr_source_crop(page, rect, assets, kind):
    asset = _image(page, _padded(rect, page), assets, dpi=180)
    reason = f"ocr_{kind}_source_region" if kind in OCR_GRAPHICS else "ocr_region_needs_review"
    return {"kind": OCR_GRAPHICS.get(kind, "image"), "sources": [asset.source], "asset": asset, "reason": reason}


def only_solid_ocr_regions(page, sources, layout):
    if layout.unreadable_region != "omit_solid":
        return False
    raster = page.get_pixmap(dpi=216, colorspace=pdf.csRGB, alpha=False)
    if raster.is_unicolor or not sources:
        return raster.is_unicolor
    # Check the remaining paper before dropping the last region. Unboxed ink needs a full-page crop.
    masked = pdf.Pixmap(raster, 1)
    for source in sources:
        rect = pdf.Rect(source.bbox) * pdf.Matrix(3, 3)
        masked.set_rect(rect.irect, (0, 0, 0, 0))
    # All removed pixels are transparent. The remaining opaque pixels must have one color.
    return masked.color_count() <= 2


def _linked_text_region(page, rect, *, right_text_edge=None):
    """Check the source for repeated connectors across a wide text region."""
    if rect.width < .55 * page.rect.width or rect.height < .025 * page.rect.height:
        return False
    dpi = 144
    raster = page.get_pixmap(clip=rect, dpi=dpi, colorspace=pdf.csGRAY, alpha=False)
    width, height = raster.width, raster.height
    pixels = raster.samples
    if not pixels or pixels.translate(DIAGRAM_PAPER).count(1) < .6 * width * height:
        return False
    rows = [pixels[y:y + width].translate(DIAGRAM_INK) for y in range(0, len(pixels), raster.stride)]
    min_row_gap = max(6, round(.006 * page.rect.height * dpi / 72))
    context = max(8, min(34, round(.24 * height)))
    left_zone, right_zone = round(.34 * width), round(.65 * width)
    min_text_ink = max(24, round(.047 * width))
    # Split text boxes already establish the two sides. A connector may be as
    # short as the gap before an explanation, or be included in its OCR box.
    min_length = (.036 if right_text_edge is not None else .075) * width
    right_edge = None if right_text_edge is None else right_text_edge * dpi / 72 - raster.x
    connectors = []
    for y, row in enumerate(rows):
        for match in DIAGRAM_INK_RUN.finditer(row):
            left, right = match.span()
            if (not .12 * width <= left <= .62 * width or not .42 * width <= right <= .72 * width
                    or not min_length <= right - left <= .44 * width):
                continue
            if right_edge is None:
                nearby = rows[max(0, y - context):y + context + 1]
                if (sum(line[:left_zone].count(1) for line in nearby) < min_text_ink
                        or sum(line[right_zone:].count(1) for line in nearby) < min_text_ink):
                    continue
            elif left > right_edge + .02 * width or right < right_edge - .08 * width:
                continue
            # Distinct strokes share a horizontal corridor and end near the same text column.
            if any(y - previous_y >= min_row_gap and abs(right - previous_right) <= .10 * width
                   and min(right, previous_right) - max(left, previous_left) >= .035 * width
                   for previous_y, previous_left, previous_right in connectors):
                return True
            connectors.append((y, left, right))
    return False


def _split_linked_regions(page, regions):
    """Find diagram groups split into OCR text and connector boxes between headings."""
    headings = [i for i, (_, proposal) in enumerate(regions)
                if proposal.kind in {"doc_title", "paragraph_title"}]
    for heading, stop in zip(headings, headings[1:] + [len(regions)]):
        start = heading + 1
        group = regions[start:stop]
        if not group or any(rect.is_empty or proposal.kind not in {"text", "image"} for rect, proposal in group):
            continue
        texts = sorted((rect for rect, proposal in group if proposal.kind == "text"), key=lambda rect: rect.x0)
        if len(texts) < 3:
            continue
        # Partition at the widest clear horizontal gutter between the text boxes.
        split, left_end = max(enumerate(accumulate((rect.x1 for rect in texts[:-1]), max), 1),
                              key=lambda candidate: texts[candidate[0]].x0 - candidate[1])
        left, right = texts[:split], texts[split:]
        right_start = right[0].x0
        if right_start - left_end < .03 * page.rect.width:
            continue
        overlap = min(max(rect.y1 for rect in left), max(rect.y1 for rect in right)) - max(
            min(rect.y0 for rect in left), min(rect.y0 for rect in right)
        )
        if overlap <= 0 or any(proposal.kind == "image" and (rect.x0 < left_end or rect.x1 > right_start)
                               for rect, proposal in group):
            continue
        bounds = pdf.Rect()
        for rect, _ in group:
            bounds |= rect
        if (bounds.y0 < regions[heading][0].y1 or (stop < len(regions) and bounds.y1 > regions[stop][0].y0)
                or bounds.height > .16 * page.rect.height):
            continue
        if _linked_text_region(page, bounds, right_text_edge=right_start):
            yield start, stop, bounds


def _reference_table_rows(text):
    """Read only a two-column Markdown table with plain labels and page numbers."""
    rows = [line.strip().split("|") for line in text.strip().splitlines()]
    if len(rows) < 3 or any(len(row) != 4 or row[0] or row[-1] for row in rows):
        return []
    if not all(re.fullmatch(r":?-{3,}:?", cell.strip()) for cell in rows[1][1:3]):
        return []
    entries = [(row[1].strip(), row[2].strip()) for row in rows[:1] + rows[2:]]
    if any(not any(char.isalpha() for char in label) or UNRELIABLE.search(label)
           or ALLOWED_TEXT.search(label) or OCR_MARKUP.search(label) or not re.fullmatch(r"[0-9]{1,4}", number)
           for label, number in entries):
        return []
    values = [int(number) for _, number in entries]
    return entries if values == sorted(values) else []


def _table_has_rules(page, rect, span):
    raster = page.get_pixmap(clip=rect, dpi=144, colorspace=pdf.csGRAY, alpha=False)
    ink = raster.samples.translate(DIAGRAM_INK)
    width, height, stride = raster.width, raster.height, raster.stride
    return (
        any(len(stroke[0]) >= span * width for y in range(0, len(ink), stride)
            for stroke in DIAGRAM_INK_RUN.finditer(ink[y:y + width]))
        or any(len(stroke[0]) >= span * height for x in range(width)
               for stroke in DIAGRAM_INK_RUN.finditer(ink[x::stride]))
    )


def _recover_reference_tables(page, blocks, proposals, candidates, layout):
    """Recover OCR rows that continue an established directory column."""
    if layout.directory_table_recovery == "disabled" or not candidates:
        return blocks
    draft = Page(number=page.number + 1, width=page.rect.width, height=page.rect.height,
                 rotation=page.rotation, blocks=blocks, proposals=proposals)
    structure = page_structure(draft, layout)
    references = set(structure.page_references)
    by_id = {block.id: block for block in blocks}
    edge_tolerance = layout.directory_table_edge_tolerance * page.rect.width
    for row in structure.rows:
        for lane in row:
            for index, key in enumerate(lane):
                if key not in candidates:
                    continue
                rect, entries = candidates[key]
                previous = next((by_id[item] for item in reversed(lane[:index]) if item in references), None)
                following = next((by_id[item] for item in lane[index + 1:] if item in references), None)
                neighbors = [block for block in (previous, following) if block is not None]
                if not any(all(abs(edge - block.sources[0].bbox[axis]) <= edge_tolerance
                               for axis, edge in ((0, rect.x0), (2, rect.x1))) for block in neighbors):
                    continue
                first, last = int(entries[0][1]), int(entries[-1][1])
                if previous and int(list(PAGE_REFERENCE.finditer(previous.text))[-1][3]) > first:
                    continue
                if following and int(PAGE_REFERENCE.search(following.text)[3]) < last:
                    continue
                if _table_has_rules(page, rect, layout.directory_table_rule_span):
                    continue
                by_id[key] = Block(id=key, kind="text", sources=[_source(page, rect)],
                                   text="\n".join(f"{label} {number}" for label, number in entries),
                                   reason="ocr_directory_entries_from_table")
    return list(by_id.values())


def _scan_blocks(page, assets, proposals, omissions, *, layout=settings.LAYOUT):
    if page.rotation or page.first_annot or page.first_widget:
        return _fallback(page, assets, "page_has_rotation_annotations_or_widgets")
    regions = []
    flat = []
    for proposal in proposals:
        rect = pdf.Rect(proposal.source.bbox) & page.rect
        if rect.is_empty:
            continue
        # A discarded graphic cannot preserve an overlapping transcription inside it.
        if proposal.kind in OCR_GRAPHICS and omit_solid_ocr_region(page, rect, layout):
            flat.append({"source": _source(page, rect), "reason": "decorative_color_block"})
        else:
            regions.append((rect, proposal))
    figure_frames = [rect for rect, proposal in regions if proposal.kind == "image"
                     and rect.width >= .45 * page.rect.width and rect.height >= 65
                     and any(child.kind in ("chart", "table") and rect.contains(inner)
                             and inner.get_area() <= .92 * rect.get_area() for inner, child in regions)]
    # A containing figure crop already preserves the subplots, their numbers and any in-frame caption.
    regions = [(rect, proposal) for rect, proposal in regions
               if proposal.kind not in ("chart", "table", "captions")
               or not any(frame.contains(rect) for frame in figure_frames)]
    graphics = [rect for rect, proposal in regions if proposal.kind in OCR_GRAPHICS]
    linked_diagrams = {
        index: rect for index, (rect, proposal) in enumerate(regions)
        if proposal.kind in {"list", "index"} and not rect.is_empty
        and not any((graphic & rect).get_area() >= .85 * rect.get_area() for graphic in graphics)
        and _linked_text_region(page, rect)
    }
    diagram_members = set()
    for start, stop, bounds in _split_linked_regions(page, regions):
        linked_diagrams[start] = bounds
        diagram_members.update(range(start + 1, stop))
    blocks = []
    reference_tables = {}
    raster = None
    for index, (rect, proposal) in enumerate(regions):
        if index in diagram_members:
            continue
        if index in linked_diagrams:
            asset = _image(page, _padded(linked_diagrams[index], page), assets, dpi=216)
            blocks.append({"kind": "image", "sources": [asset.source], "asset": asset,
                           "reason": "ocr_connected_diagram_source_region"})
            continue
        if proposal.kind in OCR_TEXT and any(
            (diagram & rect).get_area() >= .85 * rect.get_area() for diagram in linked_diagrams.values()
        ):
            continue
        if layout.section_icon_recovery == "enabled" and index + 1 < len(regions):
            label_box, label = regions[index + 1]
            news_icon = proposal.text.strip().casefold() == "news" and article_label(label.text)
            reference_icon = proposal.kind == "header" and proposal.text.strip() == "图" and label.text.strip() == "参考资料"
            untranscribed_icon = (proposal.kind in ("header", "image") and unreadable_ocr_text(proposal.text)
                                  and (article_label(label.text) or label.text.strip() == "参考资料"))
            square_icon = (.7 <= rect.width / rect.height <= 1.4 and rect.height >= 1.5 * label_box.height
                           and (reference_icon or untranscribed_icon))
            if ((news_icon or square_icon)
                    and article_icon_matches(rect, label_box, page.rect.width, page.rect.height, layout)
                    and not (untranscribed_icon and omit_solid_ocr_region(page, rect, layout))):
                asset = _image(page, _padded(rect, page), assets, dpi=180)
                blocks.append({"kind": "image", "sources": [asset.source], "asset": asset,
                               "reason": "ocr_image_source_region", "layout": "section-icon"})
                continue
        if proposal.kind in OCR_TEXT:
            if proposal.kind not in {"captions", "footnotes"} and any(
                (graphic & rect).get_area() >= rect.get_area() * .85 for graphic in graphics
            ):
                # Labels and other text inside a graphic remain in the original crop.
                continue
            if value := scan_text(proposal, page.rect.width, source_page=page):
                heading = proposal.kind in {"doc_title", "paragraph_title"}
                block = {"kind": "heading" if heading else "text", "sources": [_source(page, rect)],
                         "text": value, "reason": "ocr_transcription_review"}
                if proposal.kind in PAGE_FOOTNOTE_TYPES:
                    block["annotation"] = "footnote"
                if (proposal.kind == "text" and rect.width > page.rect.width * settings.SCAN_INDENT_MIN_WIDTH
                        and rect.height >= settings.SCAN_INDENT_MIN_HEIGHT):
                    if raster is None:
                        raster = page.get_pixmap(dpi=settings.SCAN_INDENT_DPI, colorspace=pdf.csGRAY, alpha=False)
                    block["first_line_indent"] = _scan_indent(raster, rect, page)
                blocks.append(block)
                continue
        if proposal.kind not in OCR_GRAPHICS and omit_solid_ocr_region(page, rect, layout):
            flat.append({"source": _source(page, rect), "reason": "decorative_color_block"})
            continue
        blocks.append(ocr_source_crop(page, rect, assets, proposal.kind))
        if proposal.kind in PAGE_FOOTNOTE_TYPES:
            blocks[-1]["annotation"] = "footnote"
        if proposal.kind == "table" and (entries := _reference_table_rows(proposal.text)):
            reference_tables[f"p{page.number + 1}-{len(blocks)}"] = rect, entries
    if not blocks:
        if only_solid_ocr_regions(page, [item["source"] for item in flat], layout):
            omissions.extend(flat)
            omissions.append({"source": _source(page, page.rect), "reason": "blank_scan"})
            return []
        return _fallback(page, assets, "ocr_no_recoverable_regions")
    omissions.extend(flat)
    result = [Block(id=f"p{page.number + 1}-{i}", **block) for i, block in enumerate(blocks, 1)]
    return _recover_reference_tables(page, result, proposals, reference_tables, layout)


def _illustrated_cover(page, layout):
    if page.number != 0:
        return False
    sample = page.get_pixmap(dpi=24, colorspace=pdf.csRGB, alpha=False).samples
    pixels = zip(sample[::3], sample[1::3], sample[2::3], strict=True)
    coloured = sum(max(rgb) - min(rgb) > 32 and min(rgb) < 205 for rgb in pixels)
    return coloured * 4 >= len(sample) // 3 and not omit_solid_ocr_region(page, page.rect, layout)


def _page_blocks(page, assets, proposals, headings, *, preserve_table_images=False, layout=settings.LAYOUT):
    if page.rotation or page.first_annot or page.first_widget:
        return _fallback(page, assets, "page_has_rotation_annotations_or_widgets")
    texts = _native_text(page)
    if texts is None:
        return _fallback(page, assets, "native_text_is_unreliable")
    if not texts:
        return _fallback(page, assets, "page_has_no_native_text")
    drawings = page.get_drawings()
    regions = _safe_regions(page, texts, proposals, _tables(page, drawings, texts, preserve_images=preserve_table_images))
    if regions is None:
        return _fallback(page, assets, "unresolved_region_overlap")
    partition = _region_parts(page, texts, regions, assets)
    if partition is None:
        return _fallback(page, assets, "region_splits_native_text")
    remaining, parts = partition
    body_sizes = [size for rect, value, size, _, _ in remaining
                  if rect.y0 < .75 * page.rect.height and len(value.strip()) >= 12 and size < 18]
    body_size = median(body_sizes) if body_sizes else 0
    for rect, value, size, group, superscript in remaining:
        if superscript:
            asset = _image(page, rect, assets, dpi=216)
            parts.append((rect, {"kind": "formula", "sources": [asset.source], "asset": asset,
                                 "reason": "native_superscript_preserved_as_image"}))
            continue
        heading = " ".join(value.split()).casefold() in headings or size >= 18
        block = {"kind": "heading" if heading else "text", "sources": [_source(page, rect)],
                 "text": value, "group": None if heading else group}
        if (rect.y0 >= .75 * page.rect.height and size <= .9 * body_size
                and re.match(r"^\s*[*†‡①-⑳]\s*\S", value)):
            block["annotation"] = "footnote"
        parts.append((rect, block))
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
    ordered = _reading_order(parts, page.rect.width, page.rect.height, layout)
    if not ordered:
        return _fallback(page, assets, "reading_order_is_uncertain")
    grouped = []
    previous_group = None
    previous_rect = None
    for rect, block in ordered:
        group = block.pop("group", None)
        if (group is not None and group == previous_group and previous_rect is not None and not block.get("annotation")
                and rect.y0 > previous_rect.y0 + layout.native_paragraph_line_offset * page.rect.height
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


def build_book(path, assets, *, revision, source_hash, title, default_title, language, rights, candidates,
               prefer_ocr=False, preserve_table_images=False, page_ranges=None, layout=settings.LAYOUT):
    with pdf.open(path) as document:
        inspect_pdf(document)
        count = document.page_count
        if page_ranges and any(not 1 <= first <= last <= count for first, last in page_ranges):
            raise ValueError(f"转换页码须在 1 到 {count} 之间")
        selected = {number for first, last in (page_ranges or [(1, count)]) for number in range(first, last + 1)}
        sizes = [(page.rect.width, page.rect.height) for page in document]
        proposals = defaultdict(list)
        for engine, data in candidates:
            for number, items in import_proposals(engine, data, sizes, include_captions=prefer_ocr).items():
                if number in selected:
                    proposals[number].extend(items)

        toc = [(level, _clean(label), number) for level, label, number in document.get_toc()
               if number in selected and _clean(label)]
        headings = defaultdict(set)
        for _, label, number in toc:
            headings[number].add(" ".join(label.split()).casefold())

        pages = []
        for number in sorted(selected):
            page = document[number - 1]
            omissions = []
            if page.rotation:
                # Imported model pages use an engine-specific rotated coordinate frame.
                proposals[number].clear()
            scanned = prefer_ocr and any(
                (pdf.Rect(item["bbox"]) & page.rect).get_area() >= page.rect.get_area() * .8
                for item in page.get_image_info()
            )
            if scanned:
                blocks = (_fallback(page, assets, "illustrated_cover_preserved") if _illustrated_cover(page, layout)
                          else _scan_blocks(page, assets, proposals[number], omissions, layout=layout))
            else:
                blocks = _page_blocks(page, assets, proposals[number], headings[number],
                                      preserve_table_images=preserve_table_images, layout=layout)
                if prefer_ocr and blocks[0].kind == "page":
                    blocks = _scan_blocks(page, assets, proposals[number], omissions, layout=layout)
            pages.append(Page(number=number, width=page.rect.width, height=page.rect.height,
                              rotation=page.rotation, blocks=blocks, proposals=proposals[number], omissions=omissions))

        outline = []
        page_map = {page.number: page for page in pages}
        for level, label, number in toc:
            blocks = page_map[number].blocks
            if not blocks:
                outline.append(OutlineEntry(level=level, title=label, source=page_map[number].omissions[-1].source,
                                            target=f"page-{number}"))
                continue
            match = next((block for block in blocks if block.text and
                          " ".join(block.text.split()).casefold() == " ".join(label.split()).casefold()), blocks[0])
            outline.append(OutlineEntry(level=level, title=label, source=match.sources[0], target=match.id))
        metadata = document.metadata or {}
        return Book(revision=revision, source_sha256=source_hash, source_page_count=count, pages=pages, outline=outline,
                    title=_clean(title or metadata.get("title") or default_title) or "Untitled",
                    language=language, rights=_clean(rights))
