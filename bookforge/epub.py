"""Deterministic EPUB3 export for BookIR revisions."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .extract import digest_file
from .scan_layout import page_structure, relative_box

STYLE = """body { font-family: serif; line-height: 1.45; margin: 0; }
.page-band { display: flex; align-items: flex-start; }
.page-lane { flex: none; min-width: 0; }
.page-item { min-width: 0; box-sizing: border-box; overflow-wrap: anywhere; }
.page-item > * { margin: 0; max-width: 100%; }
.flow-text { white-space: pre-wrap; }
h1.flow-text { font-size: 1.2em; line-height: 1.25; }
figure img { display: block; width: 100%; height: auto; }
table { border-collapse: collapse; width: 100%; table-layout: fixed; }
td { border: 1px solid #777; padding: .3em; }
"""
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


def _element(block):
    style = block.style
    if style is None and block.first_line_indent and block.text and not block.text[0].isspace():
        style = f"text-indent:{block.first_line_indent:.1f}em"
    attrs = f' style="{_attr(style)}"' if style else ""
    if block.text is not None:
        tag = "h1" if block.kind == "heading" else "p"
        content = _emphasis(block.text, block.bold_terms)
        if block.reason == "review_text_math_subscript":
            content = re.sub(r"([A-Za-z])_\{([A-Za-z0-9]{1,4}|[\u4e00-\u9fff]{1,4})\}", r"\1<sub>\2</sub>", content)
            content = re.sub(r"([A-Za-z₀-₉])\^\{([A-Za-z])\}", r"\1<sup>\2</sup>", content)
        return f'<{tag} id="{block.id}" class="flow-text"{attrs}>{content}</{tag}>'
    if block.cells is not None:
        rows = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
                       for row in block.cells)
        return f'<table id="{block.id}"{attrs}><tbody>{rows}</tbody></table>'
    alt = block.label or {"page": "Original page", "table": "Original table", "formula": "Original formula",
                          "vector": "Original drawing", "image": "Original illustration"}[block.kind]
    return (f'<figure id="{block.id}"{attrs}><img class="{block.kind}" src="assets/{block.asset.filename}" '
            f'alt="{_attr(alt)} · {block.sources[0].page}"/></figure>')


def _page_layout(page):
    blocks = {block.id: block for block in page.blocks}
    boxes = {identifier: relative_box(block, page) for identifier, block in blocks.items()}
    aspect = page.height / page.width
    bands = []
    previous_bottom = 0
    for row in page_structure(page).rows:
        band_top = min(boxes[identifier][1] for lane in row for identifier in lane)
        lanes = []
        previous_right = 0
        for lane in row:
            lane_left = min(boxes[identifier][0] for identifier in lane)
            lane_right = max(boxes[identifier][2] for identifier in lane)
            lane_width = lane_right - lane_left
            items = []
            item_bottom = band_top
            for identifier in lane:
                x0, y0, x1, y1 = boxes[identifier]
                indent = (x0 - lane_left) / lane_width
                width = (x1 - x0) / lane_width
                gap = max(0, y0 - item_bottom) * aspect / lane_width
                items.append(f'<div class="page-item" style="margin-left:{indent:.6%};width:{width:.6%};'
                             f'padding-top:{gap:.6%}">{_element(blocks[identifier])}</div>')
                item_bottom = max(item_bottom, y1)
            lanes.append(f'<div class="page-lane" style="margin-left:{lane_left - previous_right:.6%};'
                         f'width:{lane_width:.6%}">{"".join(items)}</div>')
            previous_right = lane_right
        gap = max(0, band_top - previous_bottom) * aspect
        bands.append(f'<div class="page-band" style="padding-top:{gap:.6%}">{"".join(lanes)}</div>')
        previous_bottom = max(boxes[identifier][3] for lane in row for identifier in lane)
    bottom_gap = max(0, 1 - previous_bottom) * aspect
    return f'<div class="page-layout" style="padding-bottom:{bottom_gap:.6%}">{"".join(bands)}</div>'


def page_xhtml(book, page):
    marker = (f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{page.number}" '
              f'aria-label="{page.number}"></span>')
    return _xhtml(book.title, book.language, marker + _page_layout(page), page.style)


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
