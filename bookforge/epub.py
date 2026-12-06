"""Deterministic EPUB3 export for BookIR revisions."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .extract import digest_file
from .geometry import same_row_gap
from .layout_settings import LAYOUT
from .list_markers import LIST_MARKER
from .notes import note_groups, page_without_numeric_margin_notes
from .scan_layout import (PAGE_REFERENCE, bounds, figure_caption_links, footer_block_ids, footer_row_numbers,
                          page_structure, relative_box, row_alignments, standalone_picture_ids)


def _em(value):
    length = f"{value:g}"
    return f'{length.removeprefix("0") if length.startswith("0.") else length}em'


def _body_style(layout):
    size = f" font-size: {_em(layout.body_font_size)};" if layout.body_font_size != 1 else ""
    vertical, horizontal = (round(value * 100, 8) for value in
                            (layout.page_padding, layout.page_padding_horizontal))
    return f"""body {{ font-family: {layout.body_font_family};{size} line-height: {layout.body_line_height:g}; margin: 0; }}
.page-layout {{ padding: {vertical:g}% {horizontal:g}%; }}
"""


def _kindle_style(layout):
    return _body_style(layout) + f""".page-band {{ margin: 0 0 {_em(layout.row_gap)}; }}
.page-item > * {{ margin: 0; max-width: 100%; }}
.page-item + .page-item {{ margin-top: {_em(layout.item_gap)}; }}
.flow-text, .toc-label {{ white-space: pre-wrap; }}
h1.flow-text {{ font-size: {_em(layout.heading_font_size)}; line-height: {layout.heading_line_height:g}; }}
.toc-number {{ white-space: nowrap; }}
figure img {{ display: block; max-width: 100%; height: auto; }}
figure img.section-icon {{ max-height: {_em(layout.section_icon_display_height)}; width: auto; }}
.page-notes, .flow-text.figure-caption {{ font-size: {_em(layout.note_font_size)}; }}
.page-notes {{ margin-bottom: {_em(layout.row_gap)}; }}
.page-notes .note-group {{ display: {"block" if layout.note_flow == "one_per_line" else "inline"}; }}
.page-notes .page-item, .page-notes .flow-text {{ display: inline; }}
.page-notes .flow-text {{ white-space: {"normal" if layout.note_wrap == "auto" else "pre-wrap"}; }}
table {{ border-collapse: collapse; width: {round(layout.table_width * 100, 8):g}%; table-layout: {layout.table_layout}; }}
td {{ border: 1px solid #777; padding: {_em(layout.table_cell_padding)}; }}
.concept-table {{ width: 100%; table-layout: fixed; }}
.concept-table td {{ border: none; padding: 0 .25em; vertical-align: top; }}
.kindle-footer {{ margin: 0; text-indent: 0; page-break-inside: avoid; }}
"""


def epub_style(layout=LAYOUT):
    concept_tracks = "repeat(3, minmax(0, 1fr))" if layout.concept_columns == "source" else "minmax(0, 1fr)"
    return _body_style(layout) + f""".page-band {{ display: flex; align-items: center; justify-content: flex-start; gap: {_em(layout.column_gap)}; }}
.page-band[data-align="center"] {{ justify-content: center; }}
.page-band[data-align="right"] {{ justify-content: flex-end; }}
.page-band[data-align="space-between"] {{ justify-content: space-between; }}
.page-band + .page-band, .page-band + .survey-pair, .survey-pair + .page-band, .survey-pair + .survey-pair {{ margin-top: {_em(layout.row_gap)}; }}
.page-lane {{  min-width: 0; }}
.page-item {{ min-width: 0; box-sizing: border-box; overflow-wrap: anywhere; }}
.page-item + .page-item {{ margin-top: {_em(layout.item_gap)}; }}
.page-item > * {{ margin: 0; max-width: 100%; }}
.page-notes {{ font-size: {_em(layout.note_font_size)}; }}
.flow-text.figure-caption {{ font-size: {_em(layout.note_font_size)} !important; }}
.page-band.with-picture {{ flex-wrap: wrap; align-items: flex-start; }}
.with-picture > .page-lane {{ flex: 1 1 10em; }}
.with-picture > .picture-lane {{ flex: 0 0 auto; width: min-content; max-width: 100%; }}
.picture-lane .captioned-picture, .picture-lane .standalone-picture {{ overflow-x: auto; }}
.picture-lane .captioned-picture img:not([width]), .picture-lane .standalone-picture img:not([width]) {{ max-width: none; width: auto; }}
.page-notes .note-group {{ display: {"block" if layout.note_flow == "one_per_line" else "inline"}; }}
.page-notes .page-item, .page-notes .flow-text {{ display: inline; }}
.page-notes .flow-text {{ font-size: 1em !important; white-space: {"normal" if layout.note_wrap == "auto" else "pre-wrap"}; overflow-wrap: anywhere; }}
.page-layout > * + .page-notes, .page-notes + .page-band {{ margin-top: {_em(layout.row_gap)}; }}
.page-layout[data-footer-placement="bottom"] {{ display: flex; flex-direction: column; min-height: 100vh; box-sizing: border-box; }}
.page-layout > [data-footer-start] {{ margin-top: auto; }}
.page-layout > * + [data-footer-start] {{ margin-top: auto; padding-top: {_em(layout.row_gap)}; }}
.survey-panel-row > .page-lane {{ width: 100%; }}
.survey-panel-row img {{ margin-inline: auto; }}
@media (min-width: 30.01em) {{
  .survey-pair {{ display: grid; align-items: start; gap: {_em(layout.row_gap)} {_em(layout.column_gap)}; }}
  .survey-pair > .page-band {{ grid-column: 1 / -1; margin-top: 0; }}
  .survey-pair > [data-survey-column="left"] {{ grid-area: 1 / 1; }}
  .survey-pair > [data-survey-column="right"] {{ grid-area: 1 / 2; }}
}}
.flow-text {{ white-space: pre-wrap; }}
h1.flow-text {{ font-size: {_em(layout.heading_font_size)}; line-height: {layout.heading_line_height:g}; }}
.page-band.toc-columns, .page-band.text-columns {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; }}
.page-band.concept-columns {{ display: grid; grid-template-columns: {concept_tracks}; align-items: start; }}
.toc-line {{ display: grid; grid-template-columns: minmax(0, 1fr) max-content; align-items: end; column-gap: .5em; }}
.toc-label {{ white-space: pre-wrap; overflow-wrap: anywhere; }}
.toc-number {{ text-align: end; white-space: nowrap; font-variant-numeric: tabular-nums; }}
@media (max-width: 30em) {{
  .page-band.toc-columns, .page-band.text-columns {{ grid-template-columns: minmax(0, 1fr); }}
}}
figure img {{ display: block; max-width: 100%; height: auto; }}
figure img.section-icon {{ max-height: {_em(layout.section_icon_display_height)}; width: auto; }}
table {{ border-collapse: collapse; width: {round(layout.table_width * 100, 8):g}%; table-layout: {layout.table_layout}; }}
td {{ border: 1px solid #777; padding: {_em(layout.table_cell_padding)}; }}
"""


STYLE = epub_style()
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def _attr(value):
    return escape(value, quote=True)


def _xhtml(title, language, html, style=None):
    attrs = f' style="{_attr(style)}"' if style else ""
    return (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{_attr(language)}" lang="{_attr(language)}"><head><meta charset="UTF-8"/>'
            f'<title>{escape(title)}</title><link rel="stylesheet" href="book.css"/></head><body{attrs}>{html}</body></html>')


@dataclass
class _Link:
    label: str
    url: str
    children: list["_Link"] = field(default_factory=list)


def _list(links):
    if not links:
        return ""
    items = (f'<li><a href="{_attr(link.url)}">{escape(link.label)}</a>{_list(link.children)}</li>'
             for link in links)
    return f"<ol>{''.join(items)}</ol>"


def _toc(book):
    root = _Link("", "")
    levels = [(0, root)]
    included = [page.number for page in book.pages if not page.excluded]
    included_set = set(included)
    for entry in book.outline:
        if entry.source.page not in included_set:
            continue
        while levels[-1][0] >= entry.level:
            levels.pop()
        link = _Link(entry.title, f"p{entry.source.page}.xhtml#{entry.target}")
        levels[-1][1].children.append(link)
        levels.append((entry.level, link))
    return root.children or [_Link(book.title, f"p{included[0]}.xhtml")]


def _emphasis(text, terms):
    if not terms:
        return escape(text)
    matches = []
    for term in sorted(set(terms)):
        pattern = re.escape(term)
        match = re.search(pattern + r"(?=[（(][A-Za-z])", text) or re.search(pattern, text)
        if match:
            matches.append((match.start(), match.end()))
    parts = []
    end = 0
    for start, stop in sorted(matches, key=lambda span: (span[0], -span[1])):
        if start >= end:
            parts.extend((escape(text[end:start]), f"<strong>{escape(text[start:stop])}</strong>"))
            end = stop
    return "".join([*parts, escape(text[end:])])


def _indent_style(block, layout, non_paragraph_regions):
    if not block.text or block.text[0].isspace():
        return None
    if layout.indent_mode == "source" and block.first_line_indent:
        return f"text-indent:{block.first_line_indent:.1f}em"
    if (layout.indent_mode == "fixed" and layout.fixed_indent and block.kind == "text"
            and not (block.annotation or block.folio or block.caption_for or block.align_page_numbers)
            and not (block.text.strip().isdigit() or LIST_MARKER.match(block.text))
            and any(source.bbox not in non_paragraph_regions for source in block.sources)):
        return f"text-indent:{_em(layout.fixed_indent)}"
    return None


def _reference_text(text, terms):
    start = 0
    for match in PAGE_REFERENCE.finditer(text):
        yield (f'<div class="toc-line"><span class="toc-label">{_emphasis(text[start:match.end(1)], terms)}</span>'
               f'{escape(match[2])}<span class="toc-number">{match[3]}</span>{escape(match[4])}</div>{match[5]}')
        start = match.end()
    if start < len(text):
        yield f'<div class="toc-label">{_emphasis(text[start:], terms)}</div>'


def _text_content(block):
    content = _emphasis(block.text, block.bold_terms)
    if block.reason == "review_text_math_subscript":
        content = re.sub(r"([A-Za-z])_\{([A-Za-z0-9]{1,4}|[\u4e00-\u9fff]{1,4})\}", r"\1<sub>\2</sub>", content)
        content = re.sub(r"([A-Za-z₀-₉])\^\{([A-Za-z])\}", r"\1<sup>\2</sup>", content)
    return content


def _element(block, layout, non_paragraph_regions, *, page_reference=False, figure_caption=False, picture_class=""):
    style = block.style
    if style is None and not page_reference:
        style = _indent_style(block, layout, non_paragraph_regions)
    attrs = f' style="{_attr(style)}"' if style else ""
    if page_reference:
        content = "".join(_reference_text(block.text, block.bold_terms))
        return f'<div id="{block.id}" class="toc-lines"{attrs}>{content}</div>'
    if block.text is not None:
        tag = "h1" if block.kind == "heading" else "p"
        content = _text_content(block)
        classes = "flow-text figure-caption" if figure_caption or block.caption_for else "flow-text"
        return f'<{tag} id="{block.id}" class="{classes}"{attrs}>{content}</{tag}>'
    if block.cells is not None:
        rows = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
                       for row in block.cells)
        return f'<table id="{block.id}"{attrs}><tbody>{rows}</tbody></table>'
    alt = block.label or {"page": "Original page", "table": "Original table", "formula": "Original formula",
                          "vector": "Original drawing", "image": "Original illustration"}[block.kind]
    figure_class = f' class="{picture_class}"' if picture_class else ""
    width = ""
    if picture_class and layout.captioned_image_size == "source":
        x0, _, x1, _ = block.asset.source.bbox
        # PDF points are 1/72 inch; XHTML image dimensions use 96 CSS pixels per inch.
        width = f' width="{max(1, round((x1 - x0) * 96 / 72))}"'
    image_class = f"{block.kind} section-icon" if block.layout == "section-icon" else block.kind
    return (f'<figure id="{block.id}"{figure_class}{attrs}><img class="{image_class}"{width} src="assets/{block.asset.filename}" '
            f'alt="{_attr(alt)} · {block.sources[0].page}"/></figure>')


def _icon_heading(row, blocks, page, layout, *, kindle=False):
    if len(row) < 2 or (len(row) != 2 and not kindle) or any(len(lane) != 1 for lane in row):
        return None
    icon, title, *extra = (blocks[lane[0]] for lane in row)
    marked = kindle and icon.layout == "section-icon"
    if (icon.kind not in ("image", "vector") or (title.kind != "heading" and not marked)
            or any(block.kind not in ("text", "heading") or block.caption_for for block in (title, *extra))):
        return None
    box = bounds(icon)
    width, height = box[2] - box[0], box[3] - box[1]
    gap = same_row_gap(box, bounds(title), page.width)
    if not marked and (gap is None or gap > layout.section_icon_gap or not .7 * height <= width <= 1.4 * height
                       or width > layout.section_icon_width * page.width or height > layout.section_icon_height * page.height):
        return None
    # KF8 readers can stack separate block containers even when a browser
    # displays them side by side. Keep both source anchors in one text line.
    image_style = f'vertical-align:middle;margin-right:{_em(layout.column_gap / layout.heading_font_size)}'
    if icon.layout == "section-icon":
        image_style += f';max-height:{_em(layout.section_icon_display_height / layout.heading_font_size)}'
    image_width = (f' width="{max(1, round(width * 96 / 72))}"'
                   if layout.captioned_image_size == "source" else "")
    icon_style = f' style="{_attr(icon.style)}"' if icon.style else ""
    alt = _attr(icon.label or ("Original drawing" if icon.kind == "vector" else "Original illustration"))
    image = (f'<span id="{icon.id}"{icon_style}><img src="assets/{icon.asset.filename}"{image_width} '
             f'style="{image_style}" alt="{alt} · {icon.sources[0].page}"/></span>')
    tag = "h1" if title.kind == "heading" else "p"
    label = _inline_text(title)
    if kindle:
        # The word joiner keeps a short label attached to the icon at large font sizes.
        label = "&#8288;" + label
    topic = "".join("&#8194;" + _inline_text(block) for block in extra)
    return (f'<div class="page-lane"><div class="page-item"><{tag} class="flow-text">'
            f'{image}{label}{topic}</{tag}></div></div>')


def _inline_text(block):
    style = f' style="{_attr(block.style)}"' if block.style else ""
    return f'<span id="{block.id}"{style}>{_text_content(block)}</span>'


def _concept_column_labels(rows, blocks, boxes):
    """Use the three printed term columns and follow shorter continuation rows."""
    labels = {}
    anchors = None
    bottom = None
    sides = ("column-left", "column-middle", "column-right")
    for row in rows:
        keys = [key for lane in row for key in lane]
        if len(keys) == 1 and blocks[keys[0]].kind == "heading":
            anchors = None
            bottom = max(boxes[key][3] for key in keys)
            continue
        if bottom is None:
            continue
        if (min(boxes[key][1] for key in keys) - bottom > .05
                or any(blocks[key].kind != "text" or blocks[key].annotation or blocks[key].folio
                       or blocks[key].caption_for or not blocks[key].text or blocks[key].text.strip().isdecimal()
                       or any(len(line.strip()) > 18 for line in blocks[key].text.splitlines()) for key in keys)):
            bottom = None
            continue
        if anchors is None:
            anchors = [boxes[lane[0]][0] for lane in row]
            if (len(anchors) != 3 or any(b - a < .12 for a, b in zip(anchors, anchors[1:]))
                    or any(boxes[key][2] - boxes[key][0] > .29 for key in keys)):
                bottom = None
                continue
        matched = {key: side for key in keys for side, left in zip(sides, anchors)
                   if abs(boxes[key][0] - left) <= .025}
        if len(matched) != len(keys):
            bottom = None
            continue
        labels.update(matched)
        bottom = max(boxes[key][3] for key in keys)
    return labels


def _confirmed_columns(rows, blocks, boxes, concept_labels):
    """Join successive strips of one verified column group, including shorter last columns."""
    pending = {}
    pending_concepts = False
    output = []
    for row in rows:
        keys = [key for lane in row for key in lane]
        columns = {key: concept_labels.get(key, blocks[key].layout) for key in keys}
        if all(side in ("column-left", "column-middle", "column-right") for side in columns.values()):
            is_concept = keys[0] in concept_labels
            if pending and is_concept != pending_concepts:
                output.append(_ordered_columns(pending, boxes))
                pending = {}
            pending_concepts = is_concept
            for key, side in columns.items():
                pending.setdefault(side, []).append(key)
        else:
            if pending:
                output.append(_ordered_columns(pending, boxes))
                pending = {}
            output.append(row)
    if pending:
        output.append(_ordered_columns(pending, boxes))
    return output


def _ordered_columns(columns, boxes):
    return [sorted(columns[side], key=lambda key: (boxes[key][1], boxes[key][0]))
            for side in ("column-left", "column-middle", "column-right") if side in columns]


def _parallel_prose(row, blocks, boxes):
    if len(row) != 2:
        return False
    if all(blocks[key].layout in ("column-left", "column-right") for lane in row for key in lane):
        return True
    for lane in row:
        if any(not blocks[key].text or blocks[key].folio or blocks[key].annotation for key in lane):
            return False
        width = max(boxes[key][2] for key in lane) - min(boxes[key][0] for key in lane)
        if not .28 <= width <= .52 or not any(len(blocks[key].text) >= 35 for key in lane):
            return False
    return True


def _is_tall_survey(block, box, proposals):
    if (block.kind != "image" or box[3] - box[1] < .5
            or block.reason not in ("verified_source_region", "review_source_region")):
        return False
    if block.layout == "survey-panel":
        return True
    # Old reviewed crops have no role. Repeated inset plots in the source
    # distinguish a tall survey panel from a photograph or standalone code.
    x, y, r, bottom = block.asset.source.bbox
    plots = sorted((p.source.bbox for p in proposals if p.kind in ("image", "chart")
                    and y < p.source.bbox[1] < p.source.bbox[3] < bottom
                    and x < p.source.bbox[0] < p.source.bbox[2] < r
                    and .14 < (p.source.bbox[2] - p.source.bbox[0]) / (r - x) < .65
                    and abs(p.source.bbox[0] + p.source.bbox[2] - x - r) < .26 * (r - x)),
                   key=lambda rect: rect[1])
    return any(second[1] > first[3] for first, second in zip(plots, plots[1:]))


def _survey_panel_rows(rows, panels, blocks, boxes):
    """Keep lane order while giving each qualifying survey a complete reading line."""
    result = []
    for row in rows:
        adjacent = []
        for lane in row:
            if len(lane) == 1 and lane[0] in panels:
                if adjacent:
                    result.append(adjacent)
                    adjacent = []
                result.append([lane])
            else:
                adjacent.append(lane)
        if adjacent:
            result.append(adjacent)
    # A printed sentence may widen to a full line just below the survey.
    # Keep that continuation with its paragraph before displaying the tall image.
    single_blocks = {row[0][0] for row in rows if len(row) == 1 and len(row[0]) == 1}
    for index in range(1, len(result) - 1):
        previous, panel, following = result[index - 1:index + 2]
        if (len(panel) != 1 or panel[0][0] not in panels or len(previous) != 1
                or following[0][0] not in single_blocks):
            continue
        last, first = blocks[previous[0][-1]], blocks[following[0][0]]
        if (last.kind != "text" or first.kind != "text" or not last.text or not first.text
                or first.first_line_indent or first.folio or first.annotation or first.caption_for
                or re.search(r"[。！？.!?：:][”’」』）)]*$", last.text.rstrip())):
            continue
        left, _, right, bottom = boxes[last.id]
        x0, top, x1, _ = boxes[first.id]
        if abs(x0 - left) <= .01 and 0 <= top - bottom <= .018 and right <= boxes[panel[0][0]][0] < x1:
            result[index:index + 2] = [following, panel]
    return result


def _page_bands(page, layout, *, kindle=False):
    blocks = {block.id: block for block in page.blocks}
    boxes = {identifier: relative_box(block, page) for identifier, block in blocks.items()}
    structure = page_structure(page, layout)
    concept_labels = _concept_column_labels(structure.rows, blocks, boxes)
    rows = _confirmed_columns(structure.rows, blocks, boxes, concept_labels)
    captions = figure_caption_links(page, rows, boxes, layout)
    panels = set()
    pair_starts = {}
    pair_ends = set()
    if layout.tall_survey_panels != "columns":
        for row in rows:
            if len(row) > 1 and any(blocks[key].text for lane in row for key in lane):
                found = {lane[0] for lane in row if len(lane) == 1
                         and _is_tall_survey(blocks[lane[0]], boxes[lane[0]], page.proposals)}
                panels.update(found)
                if not kindle and layout.tall_survey_panels == "responsive" and len(row) == 2 and len(found) == 1:
                    widths = [max(boxes[k][2] for k in lane) - min(boxes[k][0] for k in lane) for lane in row]
                    pair_starts[row[0][0]] = " ".join(f"minmax(0,{width * page.width:.3f}fr)" for width in widths)
                    pair_ends.add(row[1][0])
        if panels:
            rows = _survey_panel_rows(rows, panels, blocks, boxes)
    picture_classes = dict.fromkeys(standalone_picture_ids(page), "standalone-picture")
    for key in captions.values():
        if key in blocks and blocks[key].kind in ("image", "vector"):
            picture_classes[key] = "captioned-picture"
    for key in panels:
        picture_classes.pop(key, None)
    page_references = set(structure.page_references)
    alignments = row_alignments(rows, boxes, {block.id for block in page.blocks if block.kind == "text"}, layout)
    footer_rows = footer_row_numbers(page, rows, layout)
    footer_start = len(rows)
    if not kindle and layout.footer_placement == "bottom":
        while footer_start - 1 in footer_rows:
            footer_start -= 1
    non_paragraph_regions = set()
    if layout.indent_mode == "fixed":
        non_paragraph_regions = {proposal.source.bbox for proposal in page.proposals if proposal.kind != "text"}
    bands = []
    for index, (row, alignment) in enumerate(zip(rows, alignments, strict=True)):
        if index in footer_rows:
            if layout.footer_alignment == "right":
                alignment = "right"
            if layout.footer_number_position == "last" and (numbers := footer_rows[index]):
                text_lanes = [[key for key in lane if key not in numbers] for lane in row]
                number_lanes = [[key for key in lane if key in numbers] for lane in row]
                row = [lane for lane in (*text_lanes, *number_lanes) if lane]
        text_align = alignment if alignment in ("right", "center") else "left"
        if kindle and index in footer_rows:
            footer = [blocks[key] for lane in row for key in lane]
            if all(block.text is not None for block in footer):
                content = "&#160;".join(_inline_text(block) for block in footer)
                bands.append(f'<div class="page-band"><p class="kindle-footer" style="text-align:{text_align}">{content}</p></div>')
                continue
        lanes = []
        has_picture = False
        icon_heading = _icon_heading(row, blocks, page, layout, kindle=kindle)
        for lane in ([] if icon_heading else row):
            picture = layout.captioned_image_size != "fit" and any(key in picture_classes for key in lane)
            has_picture |= picture
            items = "".join(
                f'<div class="page-item">{_element(blocks[key], layout, non_paragraph_regions,
                                                   page_reference=key in page_references,
                                                   figure_caption=key in captions, picture_class=picture_classes.get(key, ""))}</div>'
                for key in lane
            )
            lane_class = "page-lane picture-lane" if picture else "page-lane"
            lane_style = ""
            if not kindle and picture and layout.captioned_image_size == "source":
                # Give both the illustration and its reflowable text a source-sized column.
                lane_width = max(boxes[key][2] for key in lane) - min(boxes[key][0] for key in lane)
                lane_style = f' style="width:{lane_width * page.width:.2f}pt"'
            lanes.append(f'<div class="{lane_class}"{lane_style}>{items}</div>')
        classes = "page-band toc-columns" if any(page_references.intersection(lane) for lane in row) else "page-band"
        if row[0][0] in concept_labels:
            classes = "page-band concept-columns"
        elif classes == "page-band" and layout.prose_columns == "responsive" and _parallel_prose(row, blocks, boxes):
            classes += " text-columns"
        if has_picture:
            classes += " with-picture"
        if row[0][0] in panels:
            classes += " survey-panel-row"
        if kindle:
            content = icon_heading or "".join(lanes)
            keep_columns = ((classes.startswith("page-band concept-columns") and layout.concept_columns == "source")
                            or (classes == "page-band" and layout.prose_columns == "source"
                                and _parallel_prose(row, blocks, boxes)))
            if keep_columns:
                cells = "".join(f"<td>{lane}</td>" for lane in lanes)
                content = f'<table class="concept-table"><tbody><tr>{cells}</tr></tbody></table>'
            # A sequence of lanes keeps its DOM order on narrow screens and at large type sizes.
            style = f' style="text-align:{text_align}"' if icon_heading or len(lanes) == 1 else ""
            bands.append(f'<div class="page-band"{style}>{content}</div>')
            continue
        dock = ' data-footer-start=""' if index == footer_start else ""
        # Keep one copy in mobile reading order. A continuation between the two
        # bands spans both printed columns on wide readers.
        column = ""
        if row[0][0] in pair_starts:
            column = ' data-survey-column="left"'
            tracks = pair_starts[row[0][0]]
            bands.append(f'<div class="survey-pair" style="grid-template-columns:{tracks}">')
        elif row[0][0] in pair_ends:
            column = ' data-survey-column="right"'
        bands.append(f'<div class="{classes}" data-align="{alignment}"{column}{dock}>{icon_heading or "".join(lanes)}</div>')
        if row[0][0] in pair_ends:
            bands.append("</div>")
    return "".join(bands), footer_start < len(rows)


def _bands_with_notes(page, layout, notes, *, kindle=False):
    note_ids = {block.id for group in notes for block in group}
    footers = footer_block_ids(page, layout) - note_ids
    # Reflow body columns without letting margin positions split a paragraph or a lane.
    body = [block for block in page.blocks if block.id not in note_ids and block.id not in footers]
    footer = [block for block in page.blocks if block.id in footers]
    groups = []
    for group in notes:
        items = []
        for block in group:
            if items and group[0].text and group[0].text.rstrip().endswith(":") and (block.text or "")[:1].isascii():
                items.append(" ")
            items.append(f'<div class="page-item">{_element(block, layout, set())}</div>')
        groups.append(f'<div class="note-group">{"".join(items)}</div>')
    content, _ = _page_bands(page.model_copy(update={"blocks": body, "structure": None}), layout, kindle=kindle)
    separator = " " if layout.note_flow == "continuous" else ""
    note_html = f'<div class="page-notes">{separator.join(groups)}</div>'
    footer_html, docked = _page_bands(page.model_copy(update={"blocks": footer, "structure": None}), layout, kindle=kindle) if footer else ("", False)
    content += note_html + footer_html if layout.note_position == "before_footer" else footer_html + note_html
    return content, docked


def _page_layout(page, layout, *, kindle=False):
    notes = note_groups(page)
    content, docked = (_bands_with_notes(page, layout, notes, kindle=kindle) if notes
                       else _page_bands(page, layout, kindle=kindle))
    placement = ' data-footer-placement="bottom"' if docked else ""
    return f'<div class="page-layout"{placement}>{content}</div>'


def page_xhtml(book, page, *, layout=LAYOUT):
    return _render_page(book, page_without_numeric_margin_notes(page, layout), layout)


def _render_page(book, page, layout, *, kindle=False):
    marker = (f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{page.number}" '
              f'aria-label="{page.number}"></span>')
    visible = {block.id for block in page.blocks} | {f"page-{page.number}"}
    for target in dict.fromkeys(entry.target for entry in book.outline if entry.source.page == page.number):
        if target not in visible:
            marker += f'<span id="{_attr(target)}"></span>'
    return _xhtml(book.title, book.language, marker + _page_layout(page, layout, kindle=kindle), page.style)


def _write(zipfile, path, content, method=ZIP_DEFLATED):
    info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = method
    zipfile.writestr(info, content)


def write_epub(book, assets: Path, target: Path, *, layout=LAYOUT, author="", kindle=False):
    manifest, spine, files = [], [], {}
    images = {}
    omitted_margin_numbers = []

    def add(name, media, content, properties=""):
        identifier = f"item{len(manifest) + 1}"
        files[name] = content
        attrs = f' properties="{properties}"' if properties else ""
        manifest.append(f'<item id="{identifier}" href="{name}" media-type="{media}"{attrs}/>')
        return identifier

    toc = _list(_toc(book))
    included = [page for page in book.pages if not page.excluded]
    page_list = _list([_Link(str(page.number), f"p{page.number}.xhtml#page-{page.number}")
                       for page in included])
    navigation = (f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{toc}</nav>'
                  f'<nav epub:type="page-list" id="page-list"><h2>Pages</h2>{page_list}</nav>')
    add("nav.xhtml", "application/xhtml+xml", _xhtml(book.title, book.language, navigation), "nav")
    add("book.css", "text/css", _kindle_style(layout) if kindle else epub_style(layout))
    for page in included:
        visible = page_without_numeric_margin_notes(page, layout)
        omitted_margin_numbers.extend(item.model_dump(mode="json") for item in visible.omissions[len(page.omissions):])
        key = add(f"p{page.number}.xhtml", "application/xhtml+xml", _render_page(book, visible, layout, kindle=kindle))
        spine.append(f'<itemref idref="{key}"/>')
        for block in page.blocks:
            if block.asset:
                images[block.asset.filename] = block.asset
    cover = next((block.asset.filename for page in included if page.number == 1
                  for block in page.blocks if block.kind == "page" and block.reason == "illustrated_cover_preserved"), None)
    cover_meta = ""
    for name, asset in sorted(images.items()):
        path = assets / name
        if digest_file(path) != asset.sha256:
            raise ValueError(f"BookIR asset verification failed for {name}")
        identifier = add(f"assets/{name}", asset.media_type, path, "cover-image" if name == cover else "")
        if name == cover:
            cover_meta = f'<meta name="cover" content="{identifier}"/>'
    rights = f"<dc:rights>{escape(book.rights)}</dc:rights>\n" if book.rights else ""
    creator = f"<dc:creator>{escape(author)}</dc:creator>" if author else ""
    opf = f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:sha256:{book.revision}</dc:identifier>
<dc:title>{escape(book.title)}</dc:title><dc:language>{escape(book.language)}</dc:language>
{creator}{rights}{cover_meta}<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta>
</metadata><manifest>{''.join(manifest)}</manifest><spine>{''.join(spine)}</spine></package>"""
    with ZipFile(target, "w") as bundle:
        _write(bundle, "mimetype", "application/epub+zip", ZIP_STORED)
        _write(bundle, "META-INF/container.xml", CONTAINER)
        _write(bundle, "EPUB/package.opf", opf)
        for name, content in files.items():
            _write(bundle, "EPUB/" + name, content.read_bytes() if isinstance(content, Path) else content)
    return omitted_margin_numbers
