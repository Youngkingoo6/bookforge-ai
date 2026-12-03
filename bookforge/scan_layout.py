"""Resolve source-coordinate structure before writing a BookIR revision."""

from itertools import groupby, pairwise
from statistics import median
import re

import pymupdf as pdf

from .geometry import SOURCE_CROP_PADDING, article_icon_matches, article_label, boxes_near, same_row_gap
from .ir import COLUMN_LAYOUTS, SECTION_TITLES, PageStructure
from .notes import classify_margin_notes, group_notes


FIGURE_CREDIT = re.compile(r"^(?:图(?:片|像|表)?来源|资料来源|图片提供|照片来源|"
                           r"image (?:source|credit)|photo (?:source|credit))\s*[:：]", re.I)
WIDE_LABELS = {"内容概要", "关键概念", "复习题", "问题与应用", "参考资料", "案例研究", "新闻摘录"}
REVIEW_SECTIONS = {"内容概要", "关键概念", "复习题", "问题与应用"}
SURVEY_CREDIT = re.compile(r"^资料[来采]源\s*[:：]\s*IGM\s*Economic\s*Experts\s*Panel\b", re.I)


def bounds(block):
    return (min(source.bbox[0] for source in block.sources),
            min(source.bbox[1] for source in block.sources),
            max(source.bbox[2] for source in block.sources),
            max(source.bbox[3] for source in block.sources))


def _horizontal_overlap(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) / min(a[2]-a[0], b[2]-b[0])


def caption_links(blocks, page_width, page_height):
    figures = [(block, bounds(block)) for block in blocks if block.kind in ("image", "vector")
               and not block.annotation and block.layout != "section-icon"
               and bounds(block)[2]-bounds(block)[0] >= .10 * page_width
               and bounds(block)[3]-bounds(block)[1] >= .052 * page_height]
    existing = {block.id: block.caption_for for block in blocks if block.caption_for}
    text = [(block, bounds(block)) for block in blocks if block.text and not block.folio
            and not block.annotation and block.kind == "text" and block.id not in existing]
    links = {}
    for credit, region in text:
        if len(credit.text) > 370 or not FIGURE_CREDIT.match(credit.text.strip()):
            continue
        candidates = [(region[1]-box[3], figure, box) for figure, box in figures
                      if -.003 * page_height <= region[1]-box[3] <= .084 * page_height
                      and _horizontal_overlap(box, region) > .55]
        if not candidates:
            continue
        _, figure, box = min(candidates, key=lambda candidate: candidate[0])
        links[credit.id] = figure.id
        for caption, position in text:
            if (caption.id != credit.id and len(caption.text) <= 92 and position[3]-position[1] <= .049 * page_height
                    and -.003 * page_height <= position[1]-box[3] <= .035 * page_height
                    and -.0015 * page_height <= region[1]-position[3] <= .019 * page_height
                    and _horizontal_overlap(box, position) > .55
                    and _horizontal_overlap(region, position) > .6):
                links.setdefault(caption.id, figure.id)
    for figure, area in figures:
        if figure.id in existing.values() or figure.id in links.values() or area[0] <= .55*page_width:
            continue
        for caption, region in text:
            # A short quotation immediately beneath a lateral cartoon is a caption
            # when a full paragraph is running beside the pair.
            if (caption.id not in links and caption.text.strip().startswith(("“", "「"))
                    and .0029 * page_height <= region[1]-area[3] <= .025 * page_height and len(caption.text) <= 82
                    and region[3]-region[1] <= .054 * page_height and _horizontal_overlap(area, region) >= .85
                    and any(len(block.text) > 60 and box[2] <= area[0]
                            and min(box[3], area[3])-max(box[1], area[1]) > .040 * page_height for block, box in text)):
                links[caption.id] = figure.id
                break
    return links


def survey_panel_repairs(page):
    """Preserve credited survey panels and rejoin prose that wraps beneath them."""
    blocks = page.blocks
    order = [block.id for block in blocks]
    width, height = page.width, page.height
    boxes = {block.id: pdf.Rect(bounds(block)) for block in blocks}
    crops, joins = [], []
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
        order = [key for key in order if key not in covered or key == anchor.id]
        if anchor.layout in COLUMN_LAYOUTS:
            continue
        prose = [block for block in blocks if block.kind == "text" and block.id not in covered
                 and not (block.caption_for or block.annotation or block.folio or block.layout)]
        adjacent = [block for block in prose if boxes[block.id].x1 <= area.x0 + .004 * width
                    and boxes[block.id].y0 < area.y1 and boxes[block.id].y1 > area.y0]
        if not adjacent:
            continue
        preceding = max(adjacent, key=lambda block: boxes[block.id].y1)
        previous = boxes[preceding.id]
        continuation = next((block for block in prose if block.id != preceding.id
                             and -.0015 * height <= boxes[block.id].y0 - previous.y1 <= .0087 * height
                             and boxes[block.id].y0 >= area.y1
                             and abs(boxes[block.id].x0 - previous.x0) <= .008 * width
                             and boxes[block.id].width >= 1.35 * previous.width
                             and not re.match(r"^[·•（(0-9]", block.text.lstrip())), None)
        if continuation and preceding.text.rstrip()[-1] not in "。！？；：.!?;:":
            joins.append([preceding.id, continuation.id])
            order.remove(continuation.id)
        order.remove(anchor.id)
        order.insert(order.index(preceding.id) + 1, anchor.id)
    return {"source_crops": crops, "join_text": joins, "prefix": order} if crops else {}


def _column_groups(blocks, width):
    group = []
    for block in blocks:
        x0, _, x1, _ = bounds(block)
        if (block.layout or block.text in WIDE_LABELS or "扫码答题" in (block.label or "")
                or (x0 < .45 * width and x1 > .55 * width)
                or (block.kind == "heading" and x1-x0 > .32 * width and x0 < .47 * width and x1 > .53 * width)):
            if group:
                yield group
                group = []
            continue
        group.append(block)
    if group:
        yield group


def column_links(blocks, width, height, *, minimum_text_blocks=2):
    """Infer side-by-side content from aligned body ranges on both sides of a gutter."""
    result = {}
    blocks = [block for block in blocks if not block.folio and not block.annotation and not block.caption_for]
    for group in _column_groups(blocks, width):
        left = [(block, bounds(block)) for block in group if bounds(block)[2] <= .53 * width]
        right = [(block, bounds(block)) for block in group if bounds(block)[0] >= .47 * width]
        if len(left) + len(right) != len(group):
            continue
        left_text = [box for block, box in left if block.text and (box[2]-box[0] >= .20 * width)]
        right_text = [box for block, box in right if block.text and (box[2]-box[0] >= .20 * width)]
        if min(len(left_text), len(right_text)) < minimum_text_blocks:
            continue
        if median(box[2] for box in left_text) > median(box[0] for box in right_text):
            continue
        overlap = (min(max(box[3] for _, box in left), max(box[3] for _, box in right))
                   - max(min(box[1] for _, box in left), min(box[1] for _, box in right)))
        if overlap < .0315 * height:
            continue
        result.update((block.id, COLUMN_LAYOUTS[0]) for block, _ in left)
        result.update((block.id, COLUMN_LAYOUTS[-1]) for block, _ in right)
    return result


def order_float_figures(blocks, links, layouts, page_height):
    """Anchor a lateral figure after the last overlapping full paragraph."""
    order = [block.id for block in blocks]
    by_id = {block.id: block for block in blocks}
    for identifier in dict.fromkeys(links.values()):
        if by_id[identifier].layout or identifier in layouts:
            continue
        image = bounds(by_id[identifier])
        bottom = max(bounds(by_id[key])[3] for key, target in links.items() if target == identifier)
        paragraphs = [block for block in blocks if block.kind == "text" and not block.folio
                      and not block.annotation and not block.caption_for and block.id not in links
                      and not block.layout and block.id not in layouts and len(block.text) >= 55
                      and min(bottom, bounds(block)[3])-max(image[1], bounds(block)[1]) > .0015 * page_height
                      and _horizontal_overlap(image, bounds(block)) < .05]
        if paragraphs:
            anchor = max(paragraphs, key=lambda block: bounds(block)[3])
            if order.index(identifier) < order.index(anchor.id):
                order.remove(identifier)
                order.insert(order.index(anchor.id)+1, identifier)
    return order


def chapter_review_layout(page):
    """Place recognized chapter-end sections around their actual horizontal headings."""
    heads = sorted((b for b in page.blocks if b.text in REVIEW_SECTIONS and not b.folio
                    and bounds(b)[0] < .30 * page.width), key=lambda b: bounds(b)[1])
    for index, heading in enumerate(heads):
        top = bounds(heading)[3]
        bottom = bounds(heads[index+1])[1] if index + 1 < len(heads) else .89 * page.height
        section = [b for b in page.blocks if not (b.folio or b.annotation or b.caption_for)
                   and top <= bounds(b)[1] < bottom and bounds(b)[3] <= bottom + .0015 * page.height]
        if not section:
            continue
        if heading.text == "关键概念" and len(section) in (2, 3):
            ordered = sorted(section, key=lambda b: bounds(b)[0])
            starts = [bounds(b)[0] / page.width for b in ordered]
            if not all(.16 <= b-a <= .35 for a, b in zip(starts, starts[1:])):
                continue
            placements = COLUMN_LAYOUTS if len(ordered) == 3 else (COLUMN_LAYOUTS[0], COLUMN_LAYOUTS[-1])
            columns = {b.id: layout for b, layout in zip(ordered, placements, strict=True)}
        else:
            columns = column_links(section, page.width, page.height, minimum_text_blocks=1)
            if set(columns) != {b.id for b in section}:
                continue
            ordered = sorted(section, key=lambda b: (COLUMN_LAYOUTS.index(columns[b.id]), bounds(b)[1]))
        heading.layout = "section-title"
        heading.kind = "heading"
        for block in ordered:
            block.layout = columns[block.id]
        page.blocks = [b for b in page.blocks if b.id not in columns]
        after = page.blocks.index(heading) + 1
        page.blocks[after:after] = ordered


def _source_order(block):
    x0, y0, _, _ = bounds(block)
    return y0, x0


def _place_discussion_after_article(page):
    # A continuation page can have no article heading above its two columns.
    for heading in tuple(page.blocks):
        if heading.kind != "heading" or heading.text != "讨论题" or heading.layout:
            continue
        x0, top, _, bottom = bounds(heading)
        if not any(block.kind == "text" and block.text
                   and re.match(r"^1[.．、]", block.text.strip())
                   and abs(bounds(block)[0] - x0) <= .016 * page.width
                   and -.003 * page.height <= bounds(block)[1] - bottom <= .0175 * page.height
                   for block in page.blocks):
            continue
        above = sorted((block for block in page.blocks
                        if not (block.folio or block.annotation or block.caption_for)
                        and bounds(block)[3] <= top + .0015 * page.height), key=_source_order)
        groups = list(_column_groups(above, page.width))
        if not groups:
            continue
        article = groups[-1]
        if top - max(bounds(block)[3] for block in article) > .045 * page.height:
            continue
        columns = column_links(article, page.width, page.height)
        if len(columns) != len(article):
            continue
        for block in article:
            block.layout = columns[block.id]
        heading.layout = "section-title"
        page.blocks = [block for block in page.blocks if block.id not in columns]
        position = page.blocks.index(heading)
        page.blocks[position:position] = article


def _body_order_group(block):
    if block.kind != "text" or block.folio or block.annotation or block.caption_for:
        return None
    if block.layout in COLUMN_LAYOUTS:
        return "columns"
    if block.kind == "text" and not block.layout:
        return "body"
    return None


def _ordered_body(blocks):
    for group, items in groupby(blocks, _body_order_group):
        if group == "columns":
            yield from sorted(items, key=lambda block: (COLUMN_LAYOUTS.index(block.layout), _source_order(block)))
        elif group == "body":
            paragraphs = list(items)
            regions = [bounds(block) for block in paragraphs]
            # Keep the upstream order where these paragraphs could occupy separate, unresolved columns.
            if max(region[0] for region in regions) < min(region[2] for region in regions):
                paragraphs.sort(key=_source_order)
            yield from paragraphs
        else:
            yield from items


def apply_scanned_layout(page):
    page.structure = None
    classify_margin_notes(page)
    chapter_review_layout(page)
    _place_discussion_after_article(page)
    links = caption_links(page.blocks, page.width, page.height)
    layouts = column_links([block for block in page.blocks if block.id not in links], page.width, page.height)
    order = order_float_figures(page.blocks, links, layouts, page.height)
    blocks = {block.id: block for block in page.blocks}
    for identifier, target in links.items():
        blocks[identifier].caption_for = target
    for identifier, layout in layouts.items():
        blocks[identifier].layout = layout
    ordered = [blocks[identifier] for identifier in order]
    body = iter(_ordered_body(block for block in ordered if not block.annotation))
    page.blocks = [block if block.annotation else next(body) for block in ordered]


IMPRINT_LABELS = ("著作责任者", "微信公众号", "责任编辑", "标准书号", "出版发行", "电子邮箱",
                  "印刷者", "经销者", "出版社", "书名", "作者", "地址", "网址", "电话", "定价")
IMPRINT_FIELD = re.compile(
    "(" + "|".join(r"[^\S\n]*".join(label) for label in IMPRINT_LABELS) + r")([^\S\n]*)(\S.*)", re.DOTALL
)


def _imprint_fields(blocks, width):
    if not (any("ISBN" in (b.text or "") for b in blocks)
            and any((b.text or "").startswith(("出版发行", "责任编辑", "图书在版编目")) for b in blocks)):
        return {}
    fields = {}
    anchors = []
    for index, block in enumerate(blocks):
        if block.kind != "text" or block.layout or block.caption_for or block.bold_terms or block.align_page_numbers:
            continue
        if match := IMPRINT_FIELD.fullmatch(block.text or ""):
            fields[block.id] = match.end(1), match.end(2)
            anchors.append(index)
    # A value may continue at the indented column between two consecutive imprint fields.
    for first, last in zip(anchors, anchors[1:]):
        left, _, _, bottom = blocks[first].sources[0].bbox
        if abs(blocks[last].sources[0].bbox[0] - left) > .025 * width:
            continue
        pending = {}
        for block in blocks[first + 1:last]:
            x, top, _, end = block.sources[0].bbox
            if (block.kind != "text" or not block.text or block.layout or block.caption_for or block.bold_terms
                    or not .05 * width <= x - left <= .18 * width or abs(top - bottom) > end - top):
                break
            pending[block.id] = (0, 0)
            bottom = end
        else:
            fields.update(pending)
    return fields


def _same_row_layout(left, right, page_width):
    gap = same_row_gap(left, right, page_width)
    if gap is None:
        return None
    if gap <= .04:
        return "inline"
    if gap >= .16:
        return "columns"
    return None


def _header_stack(blocks):
    boxes = [block.sources[0].bbox for block in blocks]
    if sum(len(block.text.splitlines()) for block in blocks) != 2:
        return None
    if len(boxes) == 2:
        first, second = boxes
        common_width = min(first[2], second[2]) - max(first[0], second[0])
        shorter_line = min(first[3] - first[1], second[3] - second[1])
        if not (-.15 * shorter_line <= second[1] - first[3] <= .75 * shorter_line
                and common_width >= .5 * min(first[2] - first[0], second[2] - second[0])):
            return None
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def _paired_header(page, blocks):
    header_boxes = [proposal.source.bbox for proposal in page.proposals
                    if proposal.kind == "header" and proposal.source.bbox[3] <= .18 * page.height]

    def is_header(block):
        return (block.kind == "text" and not (block.layout or block.caption_for or block.align_page_numbers)
                and block.text != "[NO TEXT]" and len(block.sources) == 1
                and any(boxes_near(block.sources[0].bbox, box, page.width, page.height)
                        for box in header_boxes))

    midpoint = page.width / 2
    for candidate, group in groupby(blocks, is_header):
        if not candidate:
            continue
        run = list(group)
        left = [block for block in run if block.sources[0].bbox[2] <= midpoint]
        right = [block for block in run if block.sources[0].bbox[0] >= midpoint]
        if not (left and right and left + right == run):
            continue
        left_box, right_box = _header_stack(left), _header_stack(right)
        if left_box and right_box and _same_row_layout(left_box, right_box, page.width) == "columns":
            return {**dict.fromkeys((block.id for block in left), "header-left"),
                    **dict.fromkeys((block.id for block in right), "header-right")}
    return {}


def _original_icon_box(icon, image_boxes, page):
    # Match the OCR box before its edges were padded for rendering.
    width, height = page.width, page.height
    crop = icon.asset.source.bbox
    pad = SOURCE_CROP_PADDING
    candidates = []
    for box in image_boxes:
        x0, y0, x1, y1 = box
        padded = (max(0, x0 - pad), max(0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad))
        if (boxes_near(box, crop, width, height, x_tolerance=.00325, y_tolerance=.0023)
                or boxes_near(padded, crop, width, height)):
            candidates.append(box)
    return candidates[0] if len(candidates) == 1 else None


def _article_banners(page, blocks, captions, column_intros):
    labels = [(index, label) for index, label in enumerate(blocks)
              if index and (article_label(label.text) or label.text == "参考资料")
              and len(label.sources) == 1 and not label.caption_for]
    if not labels:
        return {}
    image_boxes = [proposal.source.bbox for proposal in page.proposals
                   if proposal.kind == "image" or (proposal.kind == "header"
                                                    and proposal.text.strip().casefold() in ("", "news"))]
    title_boxes = [proposal.source.bbox for proposal in page.proposals
                   if proposal.kind in ("header", "doc_title", "paragraph_title")]
    banners = {}
    for index, label in labels:
        icon = blocks[index - 1]
        if icon.kind not in ("image", "vector") or not icon.asset or icon.id in captions:
            continue
        icon_box = _original_icon_box(icon, image_boxes, page) or icon.asset.source.bbox
        label_box = label.sources[0].bbox
        if not article_icon_matches(icon_box, label_box, page.width, page.height):
            continue
        titles = []
        for candidate in blocks[index + 1:]:
            if (not candidate.text or len(candidate.sources) != 1 or candidate.caption_for
                    or article_label(candidate.text) or candidate.text.strip().isdecimal()
                    or (label.text == "参考资料" and candidate.id not in column_intros)):
                continue
            box = candidate.sources[0].bbox
            if ((box[0] + box[2]) / 2 < page.width / 2
                    or same_row_gap(label_box, box, page.width) is None):
                continue
            if candidate.kind == "heading" or any(
                boxes_near(box, proposal, page.width, page.height) for proposal in title_boxes
            ):
                titles.append(candidate)
        if len(titles) == 1 or (not titles and article_label(label.text)):
            banners[icon.id] = [label.id, *(title.id for title in titles)]
    return banners


def _section_icon_layout(page, blocks, captions, image_boxes):
    layout = {}
    for icon, title in pairwise(blocks):
        if (icon.kind != "image" or not icon.asset or title.kind != "heading"
                or icon.id in captions or icon.layout or title.layout or title.caption_for
                or len(title.sources) != 1):
            continue
        icon_box = _original_icon_box(icon, image_boxes, page)
        if not icon_box:
            continue
        left, top, right, bottom = icon_box
        if (right - left <= .07 * page.width and bottom - top <= .055 * page.height
                and _same_row_layout(icon_box, title.sources[0].bbox, page.width) == "inline"):
            layout[icon.id] = "section-icon"
            layout[title.id] = "section-title"
    return layout


def _column_intros(blocks, page_width):
    """Find a shared lead-in above the paired openings of an existing two-column section."""
    for is_column, group in groupby((block for block in blocks if not block.caption_for),
                                   key=lambda block: block.layout in COLUMN_LAYOUTS):
        if not is_column:
            continue
        intro, *rest = group
        if intro.layout == "column-middle" or any(block.layout == "column-middle" for block in rest):
            continue
        left = next((block for block in rest if block.layout == "column-left"), None)
        right = next((block for block in rest if block.layout == "column-right"), None)
        if not all(block and block.kind in ("text", "heading") and not block.align_page_numbers
                   and len(block.sources) == 1
                   for block in (intro, left, right)):
            continue
        label, left_box, right_box = (block.sources[0].bbox for block in (intro, left, right))
        if (label[3] <= min(left_box[1], right_box[1])
                and same_row_gap(left_box, right_box, page_width) is not None):
            yield intro.id


def page_structure(page):
    """Read persisted structure or resolve a page from a draft or older revision."""
    if page.structure is not None:
        return page.structure
    blocks = page.content_blocks
    captioned_figures = {block.caption_for for block in blocks if block.caption_for}
    column_intros = list(_column_intros(blocks, page.width))
    image_boxes = [proposal.source.bbox for proposal in page.proposals if proposal.kind == "image"]
    return PageStructure(
        column_intros=column_intros,
        paired_header=_paired_header(page, blocks),
        section_layout=_section_icon_layout(page, blocks, captioned_figures, image_boxes),
        article_banners=_article_banners(page, blocks, captioned_figures, column_intros),
        imprint_fields=_imprint_fields(blocks, page.width),
        note_groups=[[block.id for block in group] for group in group_notes(page)],
    )
