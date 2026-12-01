"""Deterministic EPUB3 export for BookIR revisions."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from .extract import digest_file

STYLE = """body { font-family: serif; line-height: 1.55; margin: 5%; }
h1, h2 { text-align: left; line-height: 1.25; }
p { margin: .35em 0; }
figure { margin: .85em 0; }
img { max-width: 100%; height: auto; }
img.page { width: 100%; }
table { border-collapse: collapse; width: 100%; }
td { border: 1px solid #777; padding: .3em; }
"""
CONTAINER = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="EPUB/package.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def _attr(value):
    return escape(value, quote=True)


def _xhtml(title, language, html):
    return (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
            f'xml:lang="{_attr(language)}" lang="{_attr(language)}"><head><meta charset="UTF-8"/>'
            f'<title>{escape(title)}</title><link rel="stylesheet" href="book.css"/></head><body>{html}</body></html>')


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
    for entry in book.outline:
        while levels[-1][0] >= entry.level:
            levels.pop()
        link = _Link(entry.title, f"p{entry.source.page}.xhtml#{entry.target}")
        levels[-1][1].children.append(link)
        levels.append((entry.level, link))
    return root.children or [_Link(book.title, "p1.xhtml")]


def _element(block):
    if block.text is not None:
        tag = "h1" if block.kind == "heading" else "p"
        return f'<{tag} id="{block.id}">{escape(block.text)}</{tag}>'
    if block.cells is not None:
        rows = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row) + "</tr>"
                       for row in block.cells)
        return f'<table id="{block.id}"><tbody>{rows}</tbody></table>'
    alt = {"page": "Original page", "table": "Original table", "formula": "Original formula",
           "vector": "Original drawing", "image": "Original illustration"}[block.kind]
    return (f'<figure id="{block.id}"><img class="{block.kind}" src="assets/{block.asset.filename}" '
            f'alt="{alt} · {block.sources[0].page}"/></figure>')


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
    page_list = _list([_Link(str(page.number), f"p{page.number}.xhtml#page-{page.number}")
                       for page in book.pages])
    navigation = (f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{toc}</nav>'
                  f'<nav epub:type="page-list" id="page-list"><h2>Pages</h2>{page_list}</nav>')
    add("nav.xhtml", "application/xhtml+xml", _xhtml(book.title, book.language, navigation), "nav")
    add("book.css", "text/css", STYLE)
    for page in book.pages:
        marker = (f'<span epub:type="pagebreak" role="doc-pagebreak" id="page-{page.number}" '
                  f'aria-label="{page.number}"/>')
        body = marker + "".join(_element(block) for block in page.blocks)
        key = add(f"p{page.number}.xhtml", "application/xhtml+xml", _xhtml(book.title, book.language, body))
        spine.append(f'<itemref idref="{key}"/>')
        for block in page.blocks:
            if block.asset:
                images[block.asset.filename] = block.asset
    for name, asset in sorted(images.items()):
        path = assets / name
        if digest_file(path) != asset.sha256:
            raise ValueError(f"BookIR asset verification failed for {name}")
        add(f"assets/{name}", asset.media_type, path)
    opf = f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="id">urn:sha256:{book.revision}</dc:identifier>
<dc:title>{escape(book.title)}</dc:title><dc:language>{escape(book.language)}</dc:language>
<dc:rights>{escape(book.rights)}</dc:rights>
<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta>
</metadata><manifest>{''.join(manifest)}</manifest><spine>{''.join(spine)}</spine></package>"""
    with ZipFile(target, "w") as bundle:
        _write(bundle, "mimetype", "application/epub+zip", ZIP_STORED)
        _write(bundle, "META-INF/container.xml", CONTAINER)
        _write(bundle, "EPUB/package.opf", opf)
        for name, content in files.items():
            _write(bundle, "EPUB/" + name, content.read_bytes() if isinstance(content, Path) else content)
