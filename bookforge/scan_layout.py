"""Source-region recovery and page layout based on relative coordinates."""

import re
from itertools import pairwise

import pymupdf as pdf

from .ir import SECTION_TITLES, PageStructure
from .layout_settings import LAYOUT
from .notes import group_notes


SURVEY_CREDIT = re.compile(r"^资料[来采]源\s*[:：]\s*IGM\s*Economic\s*Experts\s*Panel\b", re.I)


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
    for credit in (block for block in blocks if block.text and SURVEY_CREDIT.match(block.text.strip())):
        credit_box = boxes[credit.id]
        if credit_box.x0 < .48 * width:
            continue
        headers = [
            block for block in blocks if block.kind == "image" and not block.annotation
            and .27 * width < boxes[block.id].width < .46 * width
            and .47 * width <= boxes[block.id].x0 <= credit_box.x0 + .006 * width
            and boxes[block.id].x1 >= credit_box.x1
            and boxes[block.id].y0 + .065 * height < credit_box.y0 <= boxes[block.id].y0 + .77 * height
            and boxes[block.id].y1 <= credit_box.y1 + .003 * height
        ]
        if not headers:
            continue
        anchor = min(headers, key=lambda block: boxes[block.id].y0)
        frame = boxes[anchor.id]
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
                      "bbox": list(area), "label": "专家看法"})
    return crops


def relative_box(block, page):
    x0, y0, x1, y1 = bounds(block)
    return x0 / page.width, y0 / page.height, x1 / page.width, y1 / page.height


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


def page_structure(page, layout=LAYOUT):
    """Resolve every page item with the same two-axis geometry."""
    thresholds = layout.grouping_values()
    if (page.structure is not None and page.structure.rows is not None
            and all(getattr(page.structure, name) == value for name, value in thresholds.items())):
        return page.structure
    boxes = {block.id: relative_box(block, page) for block in page.blocks}
    rows = []
    previous_bottom = 0
    for band in _overlapping_runs(boxes, boxes, 1, layout.row_overlap):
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
    return PageStructure(rows=rows, **thresholds,
                         note_groups=[[block.id for block in group] for group in group_notes(page)])
