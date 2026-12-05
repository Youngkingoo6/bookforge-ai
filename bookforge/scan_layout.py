"""Source-region recovery and page layout based on relative coordinates."""

import re
from itertools import pairwise
from math import isclose

import pymupdf as pdf

from .geometry import SOURCE_CROP_PADDING, article_icon_matches
from .ir import SECTION_TITLES, PageStructure
from .layout_settings import LAYOUT
from .notes import group_notes


PAGE_REFERENCE = re.compile(r"(?m)^(.+?)([^\S\n]+)([0-9]{1,4})([^\S\n]*)(\n|$)")


def bounds(block):
    return (min(source.bbox[0] for source in block.sources),
            min(source.bbox[1] for source in block.sources),
            max(source.bbox[2] for source in block.sources),
            max(source.bbox[3] for source in block.sources))


def survey_panel_crops(page):
    """Locate source crops for survey panels without absorbing adjacent prose."""
    blocks = page.blocks
    width, height = page.width, page.height
    boxes = {block.id: pdf.Rect(bounds(block)) for block in blocks}
    crops = []
    # Follow a column-width banner, inset question and centred plot(s) down
    # to the small aligned credit line. A book may print this in either column.
    for anchor in blocks:
        frame = boxes[anchor.id]
        if (anchor.kind != "image" or anchor.annotation or not .27 * width < frame.width < .46 * width
                or not .018 * height < frame.height < .065 * height):
            continue
        inset = [b for b in blocks if b.id != anchor.id and not (b.annotation or b.folio)
                 and frame.x0 < boxes[b.id].x0 < boxes[b.id].x1 < frame.x1
                 and frame.y1 - 1 <= boxes[b.id].y0 < frame.y0 + .77 * height]
        inset.sort(key=lambda b: boxes[b.id].y0)
        if not inset:
            continue
        first = boxes[inset[0].id]
        if (inset[0].kind != "text" or first.y0 - frame.y1 > .014 * height
                or first.width < .65 * frame.width):
            continue
        bottom = frame.y1
        credit = None
        last_plot_end = None
        for block in inset:
            rect = boxes[block.id]
            if rect.y0 - bottom > .035 * height or block.kind == "heading":
                break
            if (block.kind == "image" and .14 * frame.width <= rect.width <= .65 * frame.width
                    and abs(rect.x0 + rect.x1 - frame.x0 - frame.x1) < .26 * frame.width):
                last_plot_end = rect.y1
                credit = None
            elif (block.kind == "text" and last_plot_end is not None
                  and -.003 * height <= rect.y0 - last_plot_end <= .018 * height
                  and abs(rect.x0 - first.x0) <= .015 * width and rect.width >= .55 * frame.width
                  and rect.height <= .03 * height):
                credit = block
            bottom = max(bottom, rect.y1)
        if credit is None:
            continue
        credit_box = boxes[credit.id]
        area = pdf.Rect(frame.x0 - 2, frame.y0 - 3, frame.x1 + 2, credit_box.y1 + 8)
        for omission in page.omissions:
            margin = pdf.Rect(omission.source.bbox)
            if omission.reason == "redundant_margin_number" and margin.intersects(area) and margin.x0 >= frame.x1 - 1:
                area.x1 = min(area.x1, margin.x0 - .6)
        if not pdf.Rect(0, 0, width, height).contains(area):
            continue
        covered = {block.id for block in blocks if not block.folio and not block.annotation
                   and block.layout not in ("column-left", "column-middle", "section-icon", *SECTION_TITLES)
                   and (area + (-1, -1, 1, 1)).contains(boxes[block.id])}
        if not {anchor.id, credit.id}.issubset(covered) or any(
                block.caption_for in covered
                or (area & boxes[block.id]).get_area() > .08 * boxes[block.id].get_area()
                for block in blocks if block.id not in covered and not block.folio):
            continue
        crops.append({"block": anchor.id, "cover": sorted(covered - {anchor.id}),
                      "bbox": list(area), "layout": "survey-panel", "label": "调查图组"})
    return crops


def relative_box(block, page):
    x0, y0, x1, y1 = bounds(block)
    return x0 / page.width, y0 / page.height, x1 / page.width, y1 / page.height


def standalone_picture_ids(page):
    """Use source provenance to distinguish illustrations from image-based OCR fallbacks."""
    charts = [pdf.Rect(p.source.bbox) for p in page.proposals if p.kind in ("chart", "table")]
    images = [pdf.Rect(p.source.bbox) for p in page.proposals if p.kind == "image"]
    inset_art = [pdf.Rect(p.source.bbox) for p in page.proposals if p.kind in ("image", "header", "aside_text")]
    # A tall, narrow image retained at the outer edge uses its printed width.
    # A transcription failure alone says nothing about its display size.
    margin_art = []
    for proposal in page.proposals:
        if proposal.kind == "aside_text":
            region = pdf.Rect(proposal.source.bbox)
            if (region.height >= 2 * region.width and region.width <= .12 * page.width
                    and (region.x1 <= .25 * page.width or region.x0 >= .75 * page.width)):
                margin_art.append(region)
    section_labels = [bounds(b) for b in page.blocks if b.kind == "heading"]
    section_labels.extend(p.source.bbox for p in page.proposals if p.kind == "header")
    pictures = set()
    for block in page.blocks:
        if block.kind not in ("image", "vector") or block.layout == "section-icon" or block.annotation:
            continue
        if block.reason == "review_preserved_qr":
            pictures.add(block.id)
            continue
        frame = pdf.Rect(block.asset.source.bbox)
        if (any(frame.contains(chart) for chart in charts)
                or any(article_icon_matches(frame, label, page.width, page.height) for label in section_labels)):
            continue
        if block.reason in (None, "ocr_image_source_region"):
            pictures.add(block.id)
        elif any(all(abs(a - b) <= SOURCE_CROP_PADDING + .001 for a, b in zip(frame, region))
                 for region in margin_art):
            pictures.add(block.id)
        elif block.reason in ("review_source_region", "verified_source_region") and any(
                (frame & image).get_area() >= .85 * max(frame.get_area(), image.get_area()) for image in images):
            pictures.add(block.id)
        elif (block.reason in ("review_source_region", "verified_source_region")
              and frame.width <= .2 * page.width and .65 <= frame.width / frame.height <= 1.05):
            # A verified small illustration can include its printed prompt above or below.
            # Some OCR engines describe the whole graphic as a header or a side note.
            if any((frame + (-1, -1, 1, 1)).contains(region)
                   and .85 <= region.width / region.height <= 1.15
                   and region.width >= .5 * frame.width
                   and abs(region.x0 + region.x1 - frame.x0 - frame.x1) <= .20 * frame.width
                   for region in inset_art):
                pictures.add(block.id)
    return pictures


def figure_caption_links(page, rows, boxes, layout):
    """Associate independent caption text with its illustration without changing reading order."""
    links = {b.id: b.caption_for for b in page.blocks if b.caption_for}
    if layout.figure_caption_detection == "linked":
        return links
    blocks = {b.id: b for b in page.blocks}
    regions = [p.source.bbox for p in page.proposals if p.kind in ("captions", "footnotes")]
    marked = {b.id for b in page.blocks if b.kind == "text" and len(b.sources) == 1
              and any(all(isclose(a, v, rel_tol=0, abs_tol=.001) for a, v in zip(b.sources[0].bbox, region))
                      for region in regions)}
    for row in rows:
        for lane in row:
            for index, key in enumerate(lane):
                if blocks[key].kind != "image":
                    continue
                left, _, right, bottom = boxes[key]
                pending = None
                marked_caption = False
                for candidate in lane[index + 1:]:
                    block = blocks[candidate]
                    if (block.kind != "text" or block.annotation or block.folio
                            or block.caption_for not in (None, key)):
                        break
                    x0, y0, x1, y1 = boxes[candidate]
                    gap = y0 - bottom
                    if candidate in marked or block.caption_for == key:
                        if not (left <= (x0 + x1) / 2 <= right and -.004 <= gap <= .035):
                            break
                        links[candidate] = key
                        marked_caption = True
                        pending = None
                    elif abs(x0 - left) <= .012 and x1 <= right + .012 and -.004 <= gap <= .02:
                        if (block.first_line_indent or block.layout or right - left >= .48
                                or y1 - y0 > .05 or len(row) < 2):
                            break
                        if pending or marked_caption:
                            links[candidate] = key
                            if pending:
                                links[pending] = key
                            break
                        pending = candidate
                        if candidate == lane[-1] and y1 - y0 <= .018 and len(lane) == 2:
                            links[candidate] = key
                    else:
                        break
                    bottom = y1
    return links


def row_alignment(row, boxes, layout=LAYOUT):
    lane_edges = [(min(boxes[key][0] for key in lane), max(boxes[key][2] for key in lane)) for lane in row]
    left_edge = min(left for left, _ in lane_edges)
    right_edge = max(right for _, right in lane_edges)
    if layout.alignment_priority != "margins_only":
        wide = round(right_edge - left_edge, 6) > layout.wide_row_threshold
        if wide and layout.alignment_priority == "wide_row_first":
            return "left"
        if any(round(next_left - right, 6) > layout.row_end_gap
               for (_, right), (next_left, _) in pairwise(lane_edges)):
            return "space-between"
        if wide:
            return "left"
    margin_difference = round(left_edge - (1 - right_edge), 6)
    if abs(margin_difference) <= layout.center_margin_difference:
        return "center"
    return "right" if margin_difference > 0 else "left"


def row_alignments(rows, boxes, text_blocks, layout=LAYOUT):
    """Continue the shared left edge of an established group of single-column text rows."""
    alignments = [row_alignment(row, boxes, layout) for row in rows]
    groups = []
    group = []
    left_min = left_max = previous_bottom = 0
    for index, row in enumerate(rows):
        if len(row) != 1 or len(row[0]) != 1 or row[0][0] not in text_blocks:
            group = []
            continue
        left, top, _, bottom = boxes[row[0][0]]
        left_span = max(left_max, left) - min(left_min, left)
        if (not group or round(left_span, 6) > layout.shared_left_tolerance
                or round(top - previous_bottom, 6) > layout.shared_left_row_gap):
            group = []
            groups.append(group)
            left_min = left_max = left
        group.append(index)
        left_min = min(left_min, left)
        left_max = max(left_max, left)
        previous_bottom = bottom

    for group in groups:
        if (len(group) >= layout.shared_left_min_rows
                and sum(alignments[index] == "left" for index in group) >= layout.shared_left_min_anchors):
            for index in group:
                if alignments[index] == "center":
                    alignments[index] = "left"
    return alignments


def _footer_roles(page, layout):
    start = page.height * layout.footer_region_start
    proposals = [proposal for proposal in page.proposals if proposal.kind in ("footer", "page_number")
                 and proposal.source.bbox[1] >= start]
    footers = set()
    page_numbers = set()
    adjacent_numbers = set()
    for block in page.blocks:
        if not block.text or block.annotation or block.caption_for:
            continue
        if block.folio:
            footers.add(block.id)
            if block.folio == "number":
                page_numbers.add(block.id)
            continue
        box = bounds(block)
        if box[1] < start:
            continue
        # OCR bounds and PDF crop bounds may differ slightly after float conversion.
        kinds = {
            proposal.kind for proposal in proposals
            if all(isclose(value, source, rel_tol=0, abs_tol=.001)
                   for value, source in zip(box, proposal.source.bbox, strict=True))
        }
        if kinds:
            footers.add(block.id)
            if kinds == {"page_number"}:
                page_numbers.add(block.id)
        elif block.text.strip().isdecimal():
            adjacent_numbers.add(block.id)
    return footers, page_numbers | adjacent_numbers


def footer_row_numbers(page, rows, layout=LAYOUT):
    """Map complete footer rows to their printed page-number blocks."""
    footers, numbers = _footer_roles(page, layout)
    candidates = footers | numbers
    found = {}
    for index, row in enumerate(rows):
        identifiers = {key for lane in row for key in lane}
        if identifiers & footers and identifiers <= candidates:
            found[index] = identifiers & numbers
    return found


def footer_block_ids(page, layout):
    footers, _ = _footer_roles(page, layout)
    for numbers in footer_row_numbers(page, page_structure(page, layout).rows, layout).values():
        footers.update(numbers)
    return footers


def _overlapping_runs(blocks, boxes, axis, threshold):
    """Split where the overlap falls at or below the configured threshold."""
    run = []
    far_edge = 0
    for block in sorted(blocks, key=lambda identifier: boxes[identifier][axis]):
        start, end = boxes[block][axis], boxes[block][axis + 2]
        if run and min(far_edge, end) - start <= threshold:
            yield run
            run, far_edge = [], 0
        run.append(block)
        far_edge = max(far_edge, end)
    if run:
        yield run


def _shared_lanes(previous, current, boxes, column_overlap):
    """Keep a continuing page gutter together across horizontal strips."""
    if len(previous) < 2 or len(current) != len(previous):
        return None
    lanes = []
    right_edge = 0
    for left, right in zip(previous, current, strict=True):
        left_start, left_end = min(boxes[key][0] for key in left), max(boxes[key][2] for key in left)
        right_start, right_end = min(boxes[key][0] for key in right), max(boxes[key][2] for key in right)
        if (min(left_end, right_end) - max(left_start, right_start) <= column_overlap
                or min(left_start, right_start) < right_edge):
            return None
        lanes.append([*left, *right])
        right_edge = max(left_end, right_end)
    return lanes


def _flow_rows(ids, boxes, layout):
    rows = []
    previous_bottom = 0
    for band in _overlapping_runs(ids, boxes, 1, layout.row_overlap):
        lanes = [sorted(lane, key=lambda key: (boxes[key][1], boxes[key][0]))
                 for lane in _overlapping_runs(band, boxes, 0, layout.column_overlap)]
        if rows and min(boxes[key][1] for key in band) - previous_bottom <= layout.column_continuation_gap:
            merged = _shared_lanes(rows[-1], lanes, boxes, layout.column_overlap)
            if merged is not None:
                rows[-1] = merged
            else:
                rows.append(lanes)
        else:
            rows.append(lanes)
        previous_bottom = max(boxes[key][3] for key in band)
    return rows


def _reference_columns(page, boxes, layout):
    """Find a sustained gutter with sequential page references on both sides."""
    footers, _ = _footer_roles(page, layout)
    blocks = {block.id: block for block in page.blocks if block.id not in footers}
    numbers = {
        key: [int(match[3]) for match in PAGE_REFERENCE.finditer(block.text)]
        for key, block in blocks.items()
        if block.kind == "text" and block.text and not block.annotation and not block.caption_for
    }
    anchors = [key for key, references in numbers.items() if references]
    if len(anchors) < 6 or len(anchors) * 2 < len(blocks):
        return None
    columns = list(_overlapping_runs(anchors, boxes, 0, layout.column_overlap))
    if len(columns) != 2:
        return None
    sequences = [[number for key in sorted(column, key=lambda key: boxes[key][1]) for number in numbers[key]]
                 for column in columns]
    if (any(len(sequence) < 6 or sum(a > b for a, b in pairwise(sequence)) > len(sequence) // 10
            for sequence in sequences) or sequences[0][-1] > sequences[1][0]):
        return None
    left_edge = max(boxes[key][2] for key in columns[0])
    right_edge = min(boxes[key][0] for key in columns[1])
    if left_edge >= right_edge:
        return None
    gutter = (left_edge + right_edge) / 2
    columns_top = []
    for side, column in enumerate(columns):
        top = min(boxes[key][1] for key in column)
        preceding = [
            key for key, block in blocks.items() if block.kind == "heading"
            and (boxes[key][0] >= gutter if side else boxes[key][2] <= gutter)
            and 0 <= top - boxes[key][3] <= layout.column_continuation_gap
        ]
        columns_top.append(max((boxes[key][1] for key in preceding), default=top))
    top = min(columns_top)
    before, lanes, after = [], [[], []], []
    for key in sorted(boxes, key=lambda key: (boxes[key][1], boxes[key][0])):
        x0, y0, x1, y1 = boxes[key]
        if key in footers:
            after.append(key)
        elif y1 <= top:
            before.append(key)
        elif x1 <= gutter:
            lanes[0].append(key)
        elif x0 >= gutter:
            lanes[1].append(key)
        else:
            return None
    return _flow_rows(before, boxes, layout) + [lanes] + _flow_rows(after, boxes, layout), anchors


def page_structure(page, layout=LAYOUT):
    """Resolve source coordinates into flow rows and persistent columns."""
    thresholds = layout.grouping_values()
    if (page.structure is not None and page.structure.rows is not None
            and page.structure.page_references is not None
            and all(getattr(page.structure, name) == value for name, value in thresholds.items())):
        return page.structure
    boxes = {block.id: relative_box(block, page) for block in page.blocks}
    numbered = _reference_columns(page, boxes, layout)
    rows, references = numbered if numbered is not None else (_flow_rows(boxes, boxes, layout), [])
    return PageStructure(rows=rows, page_references=references, **thresholds,
                         note_groups=[[block.id for block in group] for group in group_notes(page)])
