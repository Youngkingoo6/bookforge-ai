"""Source-region recovery and page layout based on relative coordinates."""

import re

import pymupdf as pdf

from .ir import SECTION_TITLES, PageStructure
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


def _overlapping_runs(blocks, boxes, axis):
    """Split an axis where the source boxes leave a clear gap."""
    run = []
    far_edge = 0
    for block in sorted(blocks, key=lambda identifier: boxes[identifier][axis]):
        start, end = boxes[block][axis], boxes[block][axis + 2]
        if run and start >= far_edge:
            yield run
            run, far_edge = [], 0
        run.append(block)
        far_edge = max(far_edge, end)
    if run:
        yield run


def _shared_lanes(previous, current, boxes):
    """Keep a continuing page gutter together across horizontal strips."""
    if len(previous) < 2 or len(current) != len(previous):
        return None
    lanes = []
    right_edge = 0
    for left, right in zip(previous, current, strict=True):
        left_start, left_end = min(boxes[key][0] for key in left), max(boxes[key][2] for key in left)
        right_start, right_end = min(boxes[key][0] for key in right), max(boxes[key][2] for key in right)
        if min(left_end, right_end) <= max(left_start, right_start) or min(left_start, right_start) < right_edge:
            return None
        lanes.append([*left, *right])
        right_edge = max(left_end, right_end)
    return lanes


def page_structure(page):
    """Resolve every page item with the same two-axis geometry."""
    if page.structure is not None and page.structure.rows is not None:
        return page.structure
    boxes = {block.id: relative_box(block, page) for block in page.blocks}
    rows = []
    previous_bottom = 0
    for band in _overlapping_runs(boxes, boxes, 1):
        lanes = [sorted(lane, key=lambda key: (boxes[key][1], boxes[key][0]))
                 for lane in _overlapping_runs(band, boxes, 0)]
        if rows and min(boxes[key][1] for key in band) - previous_bottom <= .045:
            merged = _shared_lanes(rows[-1], lanes, boxes)
            if merged is not None:
                rows[-1] = merged
            else:
                rows.append(lanes)
        else:
            rows.append(lanes)
        previous_bottom = max(boxes[key][3] for key in band)
    return PageStructure(rows=rows, note_groups=[[block.id for block in group] for group in group_notes(page)])
