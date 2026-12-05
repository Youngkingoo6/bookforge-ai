"""Group margin annotations by source position and apply page-local review."""

import re

import pymupdf as pdf

from .ir import Block, OmittedRegion, SourceRef

PAGE_FOOTNOTE_TYPES = {"footnote", "page_footnote"}


def _note_blocks(page):
    # Older OCR revisions retain page-footnote proposals without an annotation flag.
    boxes = [proposal.source.bbox for proposal in page.proposals if proposal.kind in PAGE_FOOTNOTE_TYPES]
    return {block.id: block for block in page.blocks if block.annotation or (
        block.text and not (block.caption_for or block.folio) and len(block.sources) == 1 and
        any(all(abs(a - b) <= .001 for a, b in zip(block.sources[0].bbox, box)) for box in boxes)
    )}

def _position(block):
    x0, y0, _, _ = block.sources[0].bbox
    return y0, x0


def _definition(term, candidate, page, *, require_annotation=True):
    if (require_annotation and candidate.annotation != "margin") or not (candidate.text or candidate.asset):
        return False
    if re.match(r"^[^\s：:]{1,22}[：:]", (candidate.text or "").strip()):
        return False
    x, y, _, end = term.sources[0].bbox
    next_x, next_y, _, _ = candidate.sources[0].bbox
    return (abs(x - next_x) <= .0102 * page.width and next_y > y
            and -.003 * page.height <= next_y - end <= .0145 * page.height)


def _attach_definition_continuations(page, groups):
    """Recover OCR lines following an unfinished definition in the same narrow margin."""
    if not groups:
        return groups
    grouped = {b.id for group in groups for b in group}
    candidates = [b for b in page.blocks if b.id not in grouped and b.kind == "text" and b.text
                  and not (b.annotation or b.caption_for or b.folio or b.layout or b.align_page_numbers)
                  and len(b.sources) == 1 and b.sources[0].bbox[2] - b.sources[0].bbox[0] <= .22 * page.width
                  and not _margin_number(b.text) and not re.match(r"^[^\n：:]{1,30}[：:]", b.text.strip())]
    for group in groups:
        term = group[0]
        if term.annotation != "margin" or not re.match(r"^[^\s：:]{1,22}[：:]", (term.text or "").strip()):
            continue
        last = group[-1]
        while last.text and not re.search(r"[。！？.!?：:][”’」』）)]*$", last.text.rstrip()):
            left, _, right, bottom = last.sources[0].bbox
            if right - left > .22 * page.width:
                break
            # A continuation starts on the next printed line. A new term or an
            # ambiguous pair of blocks at that position must remain independent.
            following = [b for b in candidates if _definition(last, b, page, require_annotation=False)
                         and -.002 * page.height <= b.sources[0].bbox[1] - bottom <= .005 * page.height
                         and abs(b.sources[0].bbox[0] - left) <= .006 * page.width]
            if len(following) != 1:
                break
            last = following[0]
            candidates.remove(last)
            group.append(last)
    return groups


def group_notes(page, blocks=None):
    pending = sorted((_note_blocks(page) if blocks is None else blocks).values(), key=_position)
    groups = []
    while pending:
        block = pending.pop(0)
        group = [block]
        if block.annotation == "margin" and re.fullmatch(r"[^\n：:]{1,30}[：:]", (block.text or "").strip()):
            following = next((item for item in pending if _definition(block, item, page)), None)
            if following:
                pending.remove(following)
                group.append(following)
        groups.append(group)
    preferred = {identifier: position for position, identifier in enumerate(page.note_order)}
    groups.sort(key=lambda group: preferred.get(group[0].id, len(preferred)))
    return _attach_definition_continuations(page, groups)


def note_groups(page, structure=None):
    structure = page.structure if structure is None else structure
    blocks = _note_blocks(page)
    if structure is None or {key for group in structure.note_groups for key in group} != blocks.keys():
        return group_notes(page, blocks)
    groups = [[blocks[identifier] for identifier in group] for group in structure.note_groups]
    return _attach_definition_continuations(page, groups)


def _margin_number(text):
    """Match a whole margin number, including a printed or OCR-escaped trailing star."""
    return re.fullmatch(r"(\d+)(?:\\?\*)?", (text or "").strip())


def margin_number_ids(page, *, include_annotations=False):
    for block in page.blocks:
        if (block.folio or (block.annotation and not include_annotations)
                or not (number := _margin_number(block.text))):
            continue
        x0, y0, x1, y1 = block.sources[0].bbox
        narrow = x1 - x0 < .05 * page.width and (x1 < .10 * page.width or x0 > .89 * page.width)
        joined_to_symbol = (len(number[1]) == 3 and x1 - x0 < .09 * page.width
                            and x0 > .85 * page.width and x1 > .90 * page.width)
        if (narrow or joined_to_symbol) and .08 * page.height < y0 < y1 < .90 * page.height:
            yield block.id


def _margin_reference_rows(page):
    prose = [block.sources[0].bbox for block in page.blocks if block.kind == "text" and not block.annotation
             and len((block.text or "").strip()) >= 12]
    rows = list(prose)
    for block in page.blocks:
        if block.kind != "heading" or not re.match(r"^\d+(?:[.．]\d+)+\s+\S", (block.text or "").strip()):
            continue
        left, top, right, bottom = block.sources[0].bbox
        # A short section title leaves unused space inside the body column. Only the
        # area outside the subsequent aligned paragraph is evidence of a margin.
        below = [box for box in prose if 0 <= box[1] - bottom <= .12 * page.height
                 and abs(box[0] - left) <= .025 * page.width and box[2] - box[0] >= .40 * page.width]
        if below:
            paragraph = min(below, key=lambda box: box[1])
            rows.append((min(left, paragraph[0]), top, max(right, paragraph[2]), bottom))
    return rows


def _printed_folio_boxes(page, layout):
    """Find printed page numbers paired with an adjacent footer label on the same line."""
    start = page.height * layout.footer_region_start
    labels = [p.source.bbox for p in page.proposals if p.kind == "footer"
              and p.text.strip() and p.source.bbox[1] >= start]
    folios = []
    for proposal in page.proposals:
        if proposal.kind != "page_number" or not proposal.text.strip().isdecimal():
            continue
        box = proposal.source.bbox
        if box[1] >= start and any(
                min(box[3], label[3]) > max(box[1], label[1])
                and 0 <= max(label[0] - box[2], box[0] - label[2]) < .05 * page.width for label in labels):
            folios.append(box)
    return folios


def _outside_printed_folio(box, folios, width):
    return any(box[3] < top and ((left > width / 2 and right < box[0])
                                 or (right < width / 2 and left > box[2]))
               for left, top, right, _ in folios)


def _beside_section_icon(box, page):
    """An outer margin number can share the title row with a verified section icon."""
    for block in page.blocks:
        if block.layout != "section-icon":
            continue
        left, top, _, bottom = block.sources[0].bbox
        if 0 <= left - box[2] <= .03 * page.width and top <= box[1] < box[3] <= bottom:
            return True
    return False


def page_without_numeric_margin_notes(page, layout):
    if layout.numeric_margin_notes == "keep":
        return page
    groups = note_groups(page)
    grouped = {block.id for group in groups for block in group}
    omit = {block.id for group in groups
            if all(block.annotation == "margin" and _margin_number(block.text) for block in group)
            for block in group if not (block.folio or block.caption_for)}
    edge_numbers = set(margin_number_ids(page))
    reference_rows = _margin_reference_rows(page) if edge_numbers else []
    folios = _printed_folio_boxes(page, layout) if edge_numbers else []
    for block in page.blocks:
        if (block.id in grouped or block.folio or block.caption_for or block.align_page_numbers
                or not _margin_number(block.text) or len(block.sources) != 1):
            continue
        box = block.sources[0].bbox
        kinds = {p.kind for p in page.proposals
                 if all(abs(x - y) <= .001 for x, y in zip(box, p.source.bbox))}
        if kinds == {"aside_text"}:
            omit.add(block.id)
            continue
        if block.id not in edge_numbers or not kinds <= {"text", "page_number"}:
            continue
        outer_number = (not block.layout and _outside_printed_folio(box, folios, page.width)
                        and (kinds == {"page_number"} or (kinds == {"text"} and _beside_section_icon(box, page))))
        beside_prose = (box[1] < page.height * layout.footer_region_start
                        and any(y0 <= (box[1] + box[3]) / 2 <= y1
                                and max(x0 - box[2], box[0] - x1) >= .03 * page.width
                                for x0, y0, x1, y1 in reference_rows))
        if (outer_number or beside_prose) and not any(
                p.kind in ("image", "chart", "table", "formula", "index")
                and p.source.bbox[0] <= box[0] and p.source.bbox[1] <= box[1]
                and p.source.bbox[2] >= box[2] and p.source.bbox[3] >= box[3] for p in page.proposals):
            omit.add(block.id)
    if not omit:
        return page
    removed = [OmittedRegion(source=source, reason="redundant_margin_number")
               for block in page.blocks if block.id in omit for source in block.sources]
    return page.model_copy(update={"blocks": [block for block in page.blocks if block.id not in omit],
                                   "note_order": [key for key in page.note_order if key not in omit],
                                   "structure": None, "omissions": [*page.omissions, *removed]})


def _note_precedes_body(term, bottom, body, headings, page):
    left, top, _, _ = body.sources[0].bbox
    gap = (top - bottom) / page.height
    if gap <= .035:
        return gap >= 0
    return gap <= .065 and any(
        term in heading.text and abs(heading.sources[0].bbox[0] - left) <= .0102 * page.width
        and bottom <= heading.sources[0].bbox[1] < heading.sources[0].bbox[3] <= top for heading in headings
    )


def _body_starting_inside_note(candidates, headings, term, x0, y0, x1, y1, page):
    for item in candidates:
        left, top, right, _ = item.sources[0].bbox
        if (item.kind != "text" or item.annotation or term not in item.text
                or right - left < .46 * page.width or not y0 < top < y1
                or not .006 * page.width <= max(x0 - right, left - x1) <= .10 * page.width):
            continue
        # At the bottom of a page the introduction can consist of only one line.
        if len(item.text) >= 45 or any(
                term in h.text and y0 <= h.sources[0].bbox[1]
                and 0 <= top - h.sources[0].bbox[3] <= .0175 * page.height
                and h.sources[0].bbox[0] < right and h.sources[0].bbox[2] > left for h in headings):
            return item
    return None


def _split_margin_prefix(block, original):
    """Locate a printed number separated from a marginal term by a visible gutter."""
    prefix = re.fullmatch(r"(\d{1,3})[ \t]+([^\s：:]{2,22}[：:](?:[ \t]*\n.+)?)", block.text.strip(), re.DOTALL)
    if not prefix or original is None or block.reason != "ocr_transcription_review" or len(block.sources) != 1:
        return None
    source = block.sources[0]
    x0, y0, x1, y1 = source.bbox
    if x0 >= .10 * original.rect.width or x1 - x0 > .22 * original.rect.width:
        return None
    pix = original.get_pixmap(clip=pdf.Rect(source.bbox), dpi=216, colorspace=pdf.csGRAY, alpha=False)
    pixels = pix.samples
    first_line_end = pix.height
    number_bottom = y1
    if "\n" in prefix[2]:
        # The number only occupies the first printed line, even if OCR includes the definition.
        rows = bytes(min(pixels[y:y + pix.width]) < 175 for y in range(0, len(pixels), pix.stride))
        line_gap = re.search(rb"(?<=\x01)\x00{3,}(?=\x01)", rows)
        if line_gap is None:
            return None
        first_line_end = line_gap.start()
        number_bottom = (pix.y + first_line_end) / 3
    ink = bytes(min(pixels[x:first_line_end * pix.stride:pix.stride]) < 175 for x in range(pix.width))
    # More than an ordinary inter-character space, with ink on both sides.
    gaps = [gap for gap in re.finditer(rb"(?<=\x01)\x00+(?=\x01)", ink)
            if gap.end() - gap.start() >= max(3, .4 * first_line_end)]
    if len(gaps) != 1:
        return None
    split_x = (gaps[0].start() + gaps[0].end()) // 2
    # A wrapped definition must fit entirely to the right of the candidate split.
    if any(min(pixels[y:y + split_x]) < 175 for y in range(first_line_end * pix.stride, len(pixels), pix.stride)):
        return None
    cut = (pix.x + (gaps[0].start() + gaps[0].end()) / 2) / 3
    if cut >= .10 * original.rect.width:
        return None
    label = block.model_copy(update={"text": prefix[2], "sources": [
        SourceRef(page=source.page, bbox=(cut, y0, x1, y1))]})
    return label, prefix[1], SourceRef(page=source.page, bbox=(x0, y0, cut, number_bottom))


def classify_margin_notes(page, *, original=None):
    """Relocate a narrow printed definition when matching prose runs beside it."""
    candidates = sorted((block for block in page.blocks if block.text and block.kind in ("text", "heading")
                         and not (block.folio or block.caption_for or block.layout)
                         and block.annotation in (None, "margin")), key=_position)
    prose = [block for block in candidates if block.kind == "text" and not block.annotation and len(block.text) >= 45
             and block.sources[0].bbox[2] - block.sources[0].bbox[0] >= .46 * page.width]
    matches = []
    deferred = []
    body_vertical_slack = .0175 * page.height
    same_left_edge = .0102 * page.width
    splits = {}
    for block in candidates:
        if split := _split_margin_prefix(block, original):
            splits[block.id] = block, split[1], split[2]
            block = split[0]
        match = re.fullmatch(r"([^\r\n：:]{2,22})[：:](.*)", block.text.strip(), re.DOTALL)
        x0, y0, x1, y1 = block.sources[0].bbox
        if not match or x1 - x0 > .22 * page.width:
            continue
        term, definition = map(str.strip, match.groups())
        following = None
        latest_body_start = y0 + body_vertical_slack
        if not definition:
            following = next((item for item in candidates if
                              item.sources[0].bbox[2] - item.sources[0].bbox[0] <= .22 * page.width
                              and _definition(block, item, page, require_annotation=False)), None)
            if following is None:
                continue
            next_left, _, next_right, next_bottom = following.sources[0].bbox
            x0, x1 = min(x0, next_left), max(x1, next_right)
            # A split note can start next to a heading and continue beside the prose.
            y1 = max(y1, next_bottom)
            latest_body_start = y1
        beside = [
            item for item in prose
            if .006 * page.width <= max(x0 - item.sources[0].bbox[2], item.sources[0].bbox[0] - x1) <= .10 * page.width
            and term in item.text
        ]
        body = next((item for item in beside if y0 <= item.sources[0].bbox[3] + body_vertical_slack
                     and item.sources[0].bbox[1] <= latest_body_start and item.sources[0].bbox[1] < y1), None)
        if body is not None:
            matches.append((block, following, term, body))
        else:
            deferred.append((block, following, term, x0, y0, x1, y1, beside))

    # Require independent evidence for a note that starts above its matching paragraph.
    anchors = [(item.id, label.sources[0].bbox[0]) for label, _, _, item in matches]
    headings = [block for block in candidates if block.kind == "heading"]
    for block, following, term, x0, y0, x1, y1, beside in deferred:
        term_left = block.sources[0].bbox[0]
        aligned = {identifier for identifier, left in anchors if abs(term_left - left) <= same_left_edge}
        if not aligned:
            continue
        body = next((item for item in beside if following and item.id in aligned
                     and _note_precedes_body(term, y1, item, headings, page)), None)
        if body is None and (x1 <= .30 * page.width or x0 >= .70 * page.width):
            body = _body_starting_inside_note(candidates, headings, term, x0, y0, x1, y1, page)
        if body is not None:
            matches.append((block, following, term, body))

    for block, following, term, body in matches:
        if block.id in splits:
            # Commit the split only after matching both the adjacent definition and body text.
            target, number, number_source = splits[block.id]
            target.text, target.sources = block.text, block.sources
            block = target
            serial = max(int(b.id.rsplit("-", 1)[1]) for b in page.blocks) + 1
            page.blocks.append(Block(id=f"p{page.number}-{serial}", kind="text", text=number, annotation="margin",
                                     sources=[number_source], reason=block.reason))
        if following:
            following.annotation = "margin"
            following.kind = "text"
        block.annotation = "margin"
        block.kind = "text"
        body.bold_terms = list(dict.fromkeys([*(body.bold_terms or []), term]))
    if matches:
        page.structure = None


def edit_note(page, block_id, action, protected=()):
    groups = note_groups(page)
    index = next((index for index, group in enumerate(groups) if any(block.id == block_id for block in group)), None)
    if action == "delete":
        if index is None and block_id not in margin_number_ids(page):
            return False
        ids = {block_id} if index is None else {block.id for block in groups[index]}
        if ids.intersection(protected) or len(page.blocks) <= len(ids):
            return False
        page.omissions.extend(OmittedRegion(source=source, reason="review_note_removed")
                              for block in page.blocks if block.id in ids for source in block.sources)
        page.blocks = [block for block in page.blocks if block.id not in ids]
        page.note_order = [key for key in page.note_order if key not in ids]
        page.structure = None
        return True
    if index is None:
        return False
    if action not in ("up", "down"):
        return False
    target = index - 1 if action == "up" else index + 1
    if not 0 <= target < len(groups):
        return False
    groups[index], groups[target] = groups[target], groups[index]
    page.note_order = [group[0].id for group in groups]
    page.structure = None
    return True
