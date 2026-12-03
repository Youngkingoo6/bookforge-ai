"""Deterministic EPUB3 export for BookIR revisions."""

from dataclasses import dataclass, field
from collections import defaultdict
from html import escape
from itertools import groupby, pairwise
from pathlib import Path
import re
from statistics import median
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .extract import digest_file
from .geometry import article_icon_matches, article_label, same_row_gap
from .notes import note_groups

STYLE = """body { font-family: serif; line-height: 1.55; margin: 5%; }
h1, h2 { text-align: left; line-height: 1.25; }
p { margin: .35em 0; }
p[role="heading"] { font-size: 1.12em; font-weight: bold; margin: .65em 0 .35em; }
figure { margin: .85em 0; }
img { max-width: 100%; height: auto; }
img.page { width: 100%; }
table { border-collapse: collapse; width: 100%; }
td { border: 1px solid #777; padding: .3em; }
.flow-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.paired-header { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: start; column-gap: .6em; font-size: min(1em, 5.8vw); margin: .35em 0; white-space: pre; }
.paired-header > div:last-child { text-align: right; }
.paired-header p { margin: 0; }
.article-banner { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: center;
  column-gap: .9em; margin: 1.4em 0 .4em; break-inside: avoid; break-after: avoid; font-size: min(1em, 5.3vw); }
.article-banner-label { display: flex; align-items: center; gap: .45em; min-width: 0; }
.article-banner-label figure { flex: 0 0 1.55em; margin: 0; }
.article-banner-label img { display: block; width: 100%; }
.article-banner p[role="heading"] { margin: 0; font-size: 1.1em; text-align: left; line-height: 1.25; }
.imprint-row { display: grid; grid-template-columns: 5em minmax(0, 1fr); column-gap: .8em; white-space: normal; }
.imprint-label { display: flex; justify-content: space-between; align-self: start; }
.imprint-value { grid-column: 2; min-width: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.flow-art img { display: block; width: 100%; }
.section-heading { margin-top: 1.4em; page-break-inside: avoid; break-after: avoid; }
.section-heading.divided { border-top: 1px dashed currentColor; padding-top: 1.3em; margin-top: 1.3em; }
.section-heading figure, .section-heading [role="heading"] { display: inline-block; vertical-align: middle; }
.section-heading figure { width: 1.35em; margin: 0 .45em 0 0; }
.section-heading figure > img { display: block; }
.section-heading [role="heading"] { font-size: 1.12em; font-weight: bold; margin: .15em 0; max-width: 85%; }
.layout-columns { table-layout: fixed; margin-top: .35em; }
.section-heading.divided ~ .layout-columns { width: 95%; margin-left: 5%; }
.layout-columns > tbody > tr > td { width: 50%; border: 0; padding: 0 .55em 0 0; vertical-align: top; overflow-wrap: anywhere; }
.layout-columns > tbody > tr > td + td { padding: 0 0 0 .55em; }
.layout-columns.cols-3 > tbody > tr > td { width: 33.33%; }
.toc-lines { display: table; width: 100%; table-layout: fixed; }
.toc-line { display: table-row; }
.toc-label, .toc-number { display: table-cell; vertical-align: bottom; }
.toc-label { white-space: pre-line; overflow-wrap: anywhere; }
.toc-number { width: 2.8em; padding-left: .3em; text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.note-margin { font-size: .82em; }
.note-footnote { font-size: .78em; }
.note-footnote img { width: 82%; }
.page-notes { border-top: 1px solid #999; margin-top: 1.2em; padding-top: .3em; }
.page-notes .note-margin, .note-entry .flow-text { white-space: normal; }
.note-entry { margin: .35em 0; }
.printed-footer { display: table; width: 100%; table-layout: fixed; margin-top: 1em; font-size: .82em; }
.folio-label, .folio-number { display: table-cell; vertical-align: bottom; }
.folio-number { text-align: right; font-variant-numeric: tabular-nums; }
.folio-label + .folio-number { width: 4em; }
.book-figure { page-break-inside: avoid; break-inside: avoid; margin-bottom: .85em; }
.book-figure figure { margin: .65em 0 .2em; }
.figure-caption { font-size: .82em; margin: .15em 0; }
html body { display: grid; grid-template-columns: minmax(0, 1fr); align-content: start; }
.book-figure, figure, .page-notes { display: flex; flex-direction: column; min-width: 0; }
figure { align-items: flex-start; }
.section-heading { display: flex; align-items: center; }
@supports (display: grid) {
  .layout-columns, .layout-columns > tbody { display: block; }
  .layout-columns > tbody > tr { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: 1.1em; }
  .layout-columns.cols-3 > tbody > tr { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .layout-columns > tbody > tr > td, .layout-columns > tbody > tr > td + td, .layout-columns.cols-3 > tbody > tr > td {
    display: block; width: auto; min-width: 0; padding: 0;
  }
  .toc-lines { display: block; }
  .toc-line { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: end; }
  .printed-footer { display: flex; align-items: end; }
  .folio-number { margin-left: auto; }
}
@media (max-width: 26em) {
  .layout-columns, .layout-columns > tbody, .layout-columns > tbody > tr,
  .layout-columns > tbody > tr > td, .layout-columns.cols-3 > tbody > tr > td { display: block; width: auto; }
  .section-heading.divided ~ .layout-columns { width: auto; margin-left: 0; }
  .layout-columns > tbody > tr > td, .layout-columns > tbody > tr > td + td { padding: 0; }
  .layout-columns > tbody > tr > td + td { margin-top: 1em; }
}
"""
COLUMN_LAYOUTS = ("column-left", "column-middle", "column-right")
SECTION_TITLES = ("section-title", "divided-section-title")
CENTER_ALIGNMENT_TOLERANCE = .11  # Applied to the sum of the normalized left and right edges.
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


def _toc_lines(text):
    pending = []
    for line in text.splitlines():
        if pair := re.fullmatch(r"(.+?)\s+([0-9]{3})\s*", line):
            title, number = pair.groups()
            yield "\n".join([*pending, title]), number
            pending.clear()
        else:
            pending.append(line)
    if pending:
        yield "\n".join(pending), ""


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
            fields[block.id] = match.groups()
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
            pending[block.id] = ("", "", block.text)
            bottom = end
        else:
            fields.update(pending)
    return fields


def _element(block, style="", *, subheading=False, inline_note=False, imprint_field=None):
    style = _attr(block.style if block.style is not None else style)
    note = f"note-{block.annotation}" if block.annotation and not inline_note else ""
    if block.text is not None:
        if block.align_page_numbers:
            attrs = f' style="{style}"' if style else ""
            rows = "".join(f'<div class="toc-line"><span class="toc-label">{escape(label)}</span>'
                           f'<span class="toc-number">{number}</span></div>'
                           for label, number in _toc_lines(block.text))
            return f'<div class="toc-lines" id="{block.id}"{attrs}>{rows}</div>'
        section = block.layout in SECTION_TITLES or subheading
        # Calibre paginates heading elements before their adjacent illustrations.
        tag = "h1" if block.kind == "heading" and not section else "p"
        if inline_note:
            tag = "span"
        role = ' role="heading" aria-level="2"' if section else ""
        classes = " ".join(filter(None, ("flow-text" if style else "", note,
                                         "figure-caption" if block.caption_for else "")))
        attrs = (f' class="{classes}"' if classes else "") + (f' style="{style}"' if style else "")
        content = _emphasis(block.text, block.bold_terms)
        if imprint_field:
            label, separator, value = imprint_field
            letters = "".join(escape(c) if c.isspace() else f"<span>{escape(c)}</span>" for c in label)
            label_html = f'<span class="imprint-label">{letters}</span>' if label else ""
            content = (f'<span class="imprint-row">{label_html}{escape(separator)}'
                       f'<span class="imprint-value">{escape(value)}</span></span>')
        if block.reason == "review_text_math_subscript":
            content = re.sub(r"([A-Za-z])_\{([A-Za-z]{1,4}|[\u4e00-\u9fff]{1,4})\}", r"\1<sub>\2</sub>", content)
            content = re.sub(r"([A-Za-z₀-₉])\^\{([A-Za-z])\}", r"\1<sup>\2</sup>", content)
        return f'<{tag} id="{block.id}"{role}{attrs}>{content}</{tag}>'
    if block.cells is not None:
        rows = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
                       for row in block.cells)
        attrs = f' style="{style}"' if style else ""
        return f'<table id="{block.id}"{attrs}><tbody>{rows}</tbody></table>'
    alt = block.label or {"page": "Original page", "table": "Original table", "formula": "Original formula",
                          "vector": "Original drawing", "image": "Original illustration"}[block.kind]
    classes = " ".join(filter(None, ("flow-art" if style else "", note)))
    attrs = (f' class="{classes}"' if classes else "") + (f' style="{style}"' if style else "")
    return (f'<figure id="{block.id}"{attrs}><img class="{block.kind}" src="assets/{block.asset.filename}" '
            f'alt="{_attr(alt)} · {block.sources[0].page}"/></figure>')


def _left_note_gutter(page, blocks):
    prose = [block for block in blocks if block.kind == "text" and len(block.text or "") >= 32
             and not block.layout and not block.caption_for
             and block.sources[0].bbox[2] - block.sources[0].bbox[0] >= .47 * page.width]
    if len(prose) < 2:
        return 0
    start = median(block.sources[0].bbox[0] for block in prose)
    aligned = [block for block in prose if abs(block.sources[0].bbox[0] - start) <= .035 * page.width
               and block.sources[0].bbox[2] >= .78 * page.width]
    return start / page.width - .09 if start >= .17 * page.width and len(aligned) >= .7 * len(prose) else 0


def _shares_left_edge(block, neighbors, page_width):
    if block.kind != "text" or block.layout or len(block.sources) != 1 or len(neighbors) != 2:
        return False
    left, top, _, bottom = block.sources[0].bbox
    line_height = bottom - top
    for neighbor, is_above in zip(neighbors, (True, False), strict=True):
        if (neighbor.kind != "text" or neighbor.layout or neighbor.caption_for
                or neighbor.style is not None or len(neighbor.sources) != 1):
            return False
        other_left, other_top, other_right, other_bottom = neighbor.sources[0].bbox
        gap = top - other_bottom if is_above else other_top - bottom
        # Both neighbors must end far enough left to fall outside the center tolerance.
        if (not 0 <= gap <= line_height or abs(other_left - left) > .006 * page_width
                or other_left + other_right > (1 - CENTER_ALIGNMENT_TOLERANCE) * page_width):
            return False
    return True


def _flow_style(block, page, previous_bottom, gutter, neighbors, imprint_field=None):
    if not block.reason or not block.reason.startswith(("ocr_", "review_text_", "review_source_region")):
        return ""
    x0 = min(source.bbox[0] for source in block.sources)
    x1 = max(source.bbox[2] for source in block.sources)
    y0 = min(source.bbox[1] for source in block.sources)
    left, right = x0 / page.width, x1 / page.width
    css = []
    if block.asset and block.kind != "page":
        css.extend((f"width:{min(100, (right-left)*112):.1f}%",
                    f"margin-left:{max(0, min(left-.07, 1-(right-left)*1.12))*100:.1f}%"))
    elif imprint_field:
        css.append("text-align:left")
    elif block.text is not None:
        origin = left
        if gutter and left >= gutter + .05:
            left, right = max(.09, left - gutter), right - gutter
        if gutter and block.kind == "heading" and abs(origin - gutter - .09) < .035:
            align = "left"
        elif left >= .26 and right >= .79:
            align = "right"
        elif (right-left) <= .6 and abs(left + right - 1) < CENTER_ALIGNMENT_TOLERANCE:
            align = "left" if _shares_left_edge(block, neighbors, page.width) else "center"
        else:
            align = "justify" if block.kind == "text" and len(block.text) > 55 else "left"
        css.append(f"text-align:{align}")
        if align == "left" and left >= .17:
            css.append(f"margin-left:{(left-.09)*100:.1f}%")
        if block.first_line_indent and not block.text[0].isspace():
            css.append(f"text-indent:{block.first_line_indent:.1f}em")
    if css and previous_bottom is not None and y0 - previous_bottom > page.height * .024:
        css.append(f"margin-top:{min(2.2, (y0-previous_bottom)/page.height*22):.1f}em")
    return ";".join(css)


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
                and any(all(abs(a - b) < .01 for a, b in zip(block.sources[0].bbox, box, strict=True))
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


def _original_icon_box(icon, image_boxes):
    # Match the OCR box before its edges were padded for rendering.
    candidates = [box for box in image_boxes
                  if all(abs(a - b) <= 1.51 for a, b in zip(box, icon.asset.source.bbox, strict=True))]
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
        icon_box = _original_icon_box(icon, image_boxes) or icon.asset.source.bbox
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
                all(abs(a - b) < .01 for a, b in zip(box, proposal, strict=True)) for proposal in title_boxes
            ):
                titles.append(candidate)
        if len(titles) == 1 or (not titles and article_label(label.text)):
            banners[icon.id] = (icon, label, *titles)
    return banners


def _article_banner(blocks):
    icon, label, *titles = blocks
    title = _element(titles[0], subheading=True) if titles else ""
    return (f'<div class="article-banner"><div class="article-banner-label">'
            f'{_element(icon)}{_element(label, subheading=True)}</div>'
            f'<div class="article-banner-title">{title}</div></div>')


def _section_icon_layout(page, blocks, captions, image_boxes):
    layout = {}
    for icon, title in pairwise(blocks):
        if (icon.kind != "image" or not icon.asset or title.kind != "heading"
                or icon.id in captions or icon.layout or title.layout or title.caption_for
                or len(title.sources) != 1):
            continue
        icon_box = _original_icon_box(icon, image_boxes)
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


def _flow_blocks(page, blocks):
    previous_bottom = None
    has_columns = any(block.layout in COLUMN_LAYOUTS for block in blocks)
    gutter = _left_note_gutter(page, blocks)
    imprint_fields = _imprint_fields(blocks, page.width)
    paired_header = _paired_header(page, blocks)
    captions = defaultdict(list)
    for block in blocks:
        if block.caption_for:
            captions[block.caption_for].append(block)
    image_boxes = [proposal.source.bbox for proposal in page.proposals if proposal.kind == "image"]
    column_intros = set(_column_intros(blocks, page.width))
    banners = _article_banners(page, blocks, captions, column_intros)
    banner_content = {block.id for banner in banners.values() for block in banner[1:]}
    section_layout = _section_icon_layout(page, blocks, captions, image_boxes)
    has_heading = False
    for index, block in enumerate(blocks):
        if block.caption_for or block.id in banner_content:
            continue
        if banner := banners.get(block.id):
            yield None, _article_banner(banner)
            has_heading = True
            previous_bottom = max(previous_bottom or 0, *(source.bbox[3] for item in banner for source in item.sources))
            continue
        placement = None if block.id in column_intros else block.layout or section_layout.get(block.id)
        heading = block.kind == "heading"
        subheading = (placement in SECTION_TITLES or
                      (heading and has_columns and (has_heading or placement in COLUMN_LAYOUTS)))
        if placement in COLUMN_LAYOUTS and block.first_line_indent and block.text and not block.text[0].isspace():
            style = f"text-indent:{block.first_line_indent:.1f}em"
        elif placement in ("section-icon", *COLUMN_LAYOUTS, *SECTION_TITLES):
            style = ""
        else:
            neighbors = (blocks[index - 1], blocks[index + 1]) if 0 < index < len(blocks) - 1 else ()
            style = _flow_style(block, page, previous_bottom, gutter, neighbors, imprint_fields.get(block.id))
        if block.id in paired_header:
            yield paired_header[block.id], _element(block)
        elif group := captions.get(block.id):
            if block.asset and block.layout in COLUMN_LAYOUTS:
                x0, _, x1, _ = block.asset.source.bbox
                width = min(100, (x1 - x0) / (.39 * page.width) * 100)
                image_style = f"width:{width:.1f}%;margin-left:auto;margin-right:auto"
            else:
                image_style = ""
            parts = _element(block, image_style) + "".join(_element(caption) for caption in group)
            attrs = f' style="{_attr(style)}"' if style else ""
            yield block.layout, f'<div class="book-figure"{attrs}>{parts}</div>'
        else:
            yield placement, _element(block, style, subheading=subheading, imprint_field=imprint_fields.get(block.id))
        has_heading |= heading
        previous_bottom = max(previous_bottom or 0, *(source.bbox[3] for source in block.sources))


def _layout_group(category, blocks):
    if category == "paired-header":
        columns = "".join(f"<div>{''.join(html for _, html in column)}</div>"
                          for _, column in groupby(blocks, key=lambda item: item[0]))
        return f'<div class="paired-header">{columns}</div>'
    if category == "columns":
        columns = {placement: [] for placement in COLUMN_LAYOUTS}
        for placement, html in blocks:
            columns[placement].append(html)
        active = [items for items in columns.values() if items]
        if len(active) == 1:
            return "".join(active[0])
        cells = "".join(f"<td>{''.join(items)}</td>" for items in active)
        cls = "layout-columns cols-3" if len(active) == 3 else "layout-columns"
        return f'<table class="{cls}" role="presentation"><tbody><tr>{cells}</tr></tbody></table>'
    if category == "section":
        return "".join(f'<div class="section-heading{" divided" if placement == "divided-section-title" else ""}">'
                       f'{icon}{html}</div>' for placement, icon, html in _section_rows(blocks))
    return "".join(html for _, html in blocks)


def _section_rows(blocks):
    icon = ""
    for placement, html in blocks:
        if placement == "section-icon":
            if icon:
                yield None, "", icon
            icon = html
        else:
            yield placement, icon, html
            icon = ""
    if icon:
        yield None, "", icon


def _layout_category(item):
    placement, _ = item
    if placement in ("header-left", "header-right"):
        return "paired-header"
    if placement in COLUMN_LAYOUTS:
        return "columns"
    if placement == "section-icon" or placement in SECTION_TITLES:
        return "section"
    return None


def _notes(page):
    parts = []
    for group in note_groups(page):
        if len(group) > 1:
            spans = " ".join(_element(item, inline_note=True) for item in group)
            parts.append(f'<div class="note-margin note-entry">{spans}</div>')
        else:
            parts.append(_element(group[0]))
    return "".join(parts)


def page_xhtml(book, page):
    marker = (f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{page.number}" '
              f'aria-label="{page.number}"></span>')
    content = [block for block in page.blocks if not block.annotation and not block.folio]
    body = marker + "".join(_layout_group(category, blocks)
                            for category, blocks in groupby(_flow_blocks(page, content), _layout_category))
    notes = _notes(page)
    if notes:
        body += f'<aside class="page-notes">{notes}</aside>'
    labels = "".join(_element(block) for block in page.blocks if block.folio == "label")
    numbers = "".join(_element(block) for block in page.blocks if block.folio == "number")
    if labels or numbers:
        footer = (f'<div class="folio-label">{labels}</div>' if labels else "")
        footer += f'<div class="folio-number">{numbers}</div>' if numbers else ""
        body += f'<footer class="printed-footer">{footer}</footer>'
    return _xhtml(book.title, book.language, body, page.style)


def _write(zipfile, path, content, method=ZIP_DEFLATED):
    info = ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = method
    zipfile.writestr(info, content)


def write_epub(book, assets: Path, target: Path):
    manifest, spine, files = [], [], {}
    images = {}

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
    add("book.css", "text/css", STYLE)
    for page in included:
        key = add(f"p{page.number}.xhtml", "application/xhtml+xml", page_xhtml(book, page))
        spine.append(f'<itemref idref="{key}"/>')
        for block in page.blocks:
            if block.asset:
                images[block.asset.filename] = block.asset
    for name, asset in sorted(images.items()):
        path = assets / name
        if digest_file(path) != asset.sha256:
            raise ValueError(f"BookIR asset verification failed for {name}")
        add(f"assets/{name}", asset.media_type, path)
    rights = f"<dc:rights>{escape(book.rights)}</dc:rights>\n" if book.rights else ""
    opf = f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:sha256:{book.revision}</dc:identifier>
<dc:title>{escape(book.title)}</dc:title><dc:language>{escape(book.language)}</dc:language>
{rights}<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta>
</metadata><manifest>{''.join(manifest)}</manifest><spine>{''.join(spine)}</spine></package>"""
    with ZipFile(target, "w") as bundle:
        _write(bundle, "mimetype", "application/epub+zip", ZIP_STORED)
        _write(bundle, "META-INF/container.xml", CONTAINER)
        _write(bundle, "EPUB/package.opf", opf)
        for name, content in files.items():
            _write(bundle, "EPUB/" + name, content.read_bytes() if isinstance(content, Path) else content)
