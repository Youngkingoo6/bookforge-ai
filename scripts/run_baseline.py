"""Measure a CPU extraction baseline and build a traceable EPUB3 prototype."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import resource
from time import perf_counter
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pymupdf as pdf

from build_benchmark import ATTRIBUTION, BOOK_URL

XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
OPENSTAX = "University Physics Volume 1, Samuel J. Ling, Jeff Sanny, William Moebs, OpenStax"
MEDIA = {"jpeg": "image/jpeg", "png": "image/png", "svg": "image/svg+xml",
         "xhtml": "application/xhtml+xml", "css": "text/css"}
CSS = """body { line-height: 1.5; margin: 4%; }
img { max-width: 100%; height: auto; }
img.page { display: block; width: 100%; }
table { border-collapse: collapse; margin: 1em 0; width: 100%; }
th, td { text-align: left; border: 1px solid #555; padding: .25em; }
.credit { font-size: .8em; }
"""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def xhtml(title, body):
    return (f'<html xmlns="{XHTML}" xmlns:epub="{EPUB}" xml:lang="en">'
            f'<head><meta charset="utf-8"/><title>{escape(title)}</title>'
            f'<link rel="stylesheet" href="book.css"/></head><body>{body}</body></html>')


def rectangle(bounds):
    return [round(v, 4) for v in bounds]


def render_crop(page, bounds, scale):
    return page.get_pixmap(clip=bounds, matrix=pdf.Matrix(scale, scale),
                           alpha=False, annots=False)


def add_asset(assets, stem, ext, content):
    name = f"images/{stem}.{ext}"
    assets[name] = content
    return name


def original_image(page, graphic):
    xref = graphic["xref"]
    if xref:
        return page.parent.extract_image(xref)
    return None


def extract_page(page, page_number, assets):
    blocks = []
    for item in page.get_text("blocks", flags=pdf.TEXTFLAGS_BLOCKS, sort=False):
        bounds, text = item[:4], item[4]
        blocks.append({"kind": "text", "bbox": rectangle(bounds), "text": text})
    for i, graphic in enumerate(page.get_image_info(xrefs=True), 1):
        original = original_image(page, graphic)
        block = {"kind": "image", "bbox": rectangle(graphic["bbox"]), "xref": graphic["xref"]}
        if original:
            ext = original["ext"]
            block["asset"] = add_asset(assets, f"source-{page_number}-{i}", ext, original["image"])
            block["smask_xref"] = original["smask"]
            if original["smask"]:
                mask = page.parent.extract_image(original["smask"])
                block["smask_asset"] = add_asset(assets, f"mask-{page_number}-{i}", mask["ext"], mask["image"])
        blocks.append(block)
    blocks.extend({"kind": "vector_path", "bbox": rectangle(draw["rect"]), "path_index": i}
                  for i, draw in enumerate(page.get_drawings()))
    tables = page.find_tables().tables
    blocks.extend({"kind": "table_candidate", "bbox": rectangle(table.bbox),
                   "cells": table.extract()} for table in tables)
    return blocks


def render_vector(page, bounds, path_count):
    paths = [d for d in page.get_drawings() if bounds.contains(d["rect"])]
    require(len(paths) == path_count, f"Expected {path_count} in-region vector paths")
    svg_paths = []
    for path in paths:
        require(path["type"] == "s" and all(item[0] == "l" for item in path["items"]),
                "Fixture vector must consist of straight strokes")
        commands = []
        for _, start, end in path["items"]:
            commands.append(f"M {start.x} {start.y} L {end.x} {end.y}")
        color = ",".join(str(round(255 * c)) for c in path["color"])
        svg_paths.append(f'<path d="{" ".join(commands)}" fill="none" '
                         f'stroke="rgb({color})" stroke-width="{path["width"]}"/>')
    view_box = f"{bounds.x0} {bounds.y0} {bounds.width} {bounds.height}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{bounds.width}" '
            f'height="{bounds.height}" viewBox="{view_box}">'
            f'<title>Worksheet drawing</title>{"".join(svg_paths)}</svg>').encode()


def table_markup(cells):
    headings = "".join(f"<th scope=\"col\">{escape(value)}</th>" for value in cells[0])
    rows = "".join("<tr>" + "".join(f"<td>{escape(value)}</td>" for value in row) + "</tr>"
                   for row in cells[1:])
    return f"<table><thead><tr>{headings}</tr></thead><tbody>{rows}</tbody></table>"


def image_markup(name, description, css_class="figure"):
    return f'<img class="{css_class}" src="{name}" alt="{escape(description)}"/>'


def worksheet(page, ground_truth, assets):
    sections, observations, coverage = [], [], []
    for i, region in enumerate(ground_truth["worksheet"], 1):
        bounds = pdf.Rect(region["bbox"])
        kind = region["kind"]
        locator = {"kind": kind, "bbox": rectangle(bounds),
                   "id": f"p{page.number + 1}-{i}", "page": page.number + 1}
        coverage.append(locator)
        observed = {"kind": kind}
        if kind in ("section", "text"):
            content = page.get_text(clip=bounds).strip()
            require(content == region["expected"], f"Fixture text mismatch at {bounds}: {content!r}")
            tag = "h1" if kind == "section" else "p"
            lang = ' xml:lang="zh-Hans" lang="zh-Hans"' if region.get("lang") else ""
            sections.append(f"<{tag}{lang}>{escape(content)}</{tag}>")
            locator["text"] = content
            if region.get("lang"):
                locator["lang"] = region["lang"]
            observed["exact_text"] = True
        elif kind == "image":
            candidates = [img for img in page.get_image_info(xrefs=True)
                          if bounds.contains(pdf.Rect(img["bbox"]))]
            require(len(candidates) == 1, "Fixture original image missing or ambiguous")
            original = original_image(page, candidates[0])
            require(original is not None and
                    sha256(original["image"]).hexdigest() == region["expected_sha256"],
                    "Fixture image bytes differ from the embedded source")
            name = add_asset(assets, "worksheet-original", original["ext"], original["image"])
            sections.append(image_markup(name, "Color reference swatch"))
            locator["asset"] = name
            observed["byte_exact"] = True
        elif kind == "vector":
            name = add_asset(assets, "worksheet-vector", "svg",
                             render_vector(page, bounds, region["expected_paths"]))
            sections.append(image_markup(name, "Two vector polylines from the worksheet"))
            locator["asset"] = name
            observed["paths"] = region["expected_paths"]
        else:
            if kind == "table":
                tables = page.find_tables(clip=bounds).tables
                observed["candidates"] = len(tables)
                if "expected" in region:
                    cells = tables[0].extract() if len(tables) == 1 else None
                    require(cells == region["expected"], "Fixture simple table cells differ")
                    sections.append(table_markup(cells))
                    locator["cells"] = cells
                    observed["exact_cells"] = sum(map(len, cells))
                    observations.append(observed)
                    continue
                observed["detected_merged_cell_gaps"] = sum(
                    cell is None for table in tables for row in table.rows for cell in row.cells
                )
            name = add_asset(assets, f"worksheet-{kind}", "png", render_crop(page, bounds, 3).tobytes("png"))
            sections.append(image_markup(name, "Original equation" if kind == "formula"
                                         else "Original table with a merged header"))
            locator.update(asset=name, representation="region_image")
            observed["fallback"] = name
        observations.append(observed)
    return "".join(sections), observations, coverage


def write_epub(path, pages, names, title_map, assets, document_hash):
    nav = "".join(f'<li><a href="{names[page]}">{escape(title)}</a></li>'
                  for page, title in title_map.items())
    page_list = "".join(f'<li><a href="{name}#page-{i}">{i}</a></li>'
                        for i, name in names.items())
    nav_doc = xhtml("Contents", f'<nav epub:type="toc" id="toc"><h1>Contents</h1><ol>{nav}</ol></nav>'
                    f'<nav epub:type="page-list" id="pages"><h2>Source pages</h2><ol>{page_list}</ol></nav>')
    content = {**pages, **assets, "nav.xhtml": nav_doc, "book.css": CSS}
    manifest, spine = [], []
    for i, name in enumerate(content):
        key = f"item-{i}"
        kind = MEDIA[name.rsplit(".", 1)[-1]]
        properties = ' properties="nav"' if name == "nav.xhtml" else ""
        manifest.append(f'<item id="{key}" href="{name}" media-type="{kind}"{properties}/>')
        if name in pages:
            spine.append(f'<itemref idref="{key}"/>')

    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    package = f'''<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:identifier id="id">urn:sha256:{document_hash}</dc:identifier>
  <dc:title>BookForge AI Phase 1 reading sample</dc:title>
  <dc:language>en</dc:language><dc:creator>BookForge AI</dc:creator>
  <dc:source>{escape(BOOK_URL)}</dc:source>
  <dc:rights>OpenStax excerpt © 2018 Rice University, CC BY 4.0. {escape(OPENSTAX)}.</dc:rights>
  <meta property="dcterms:modified">{modified}</meta>
</metadata><manifest>{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>'''
    container = ('<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="EPUB/package.opf" '
                 'media-type="application/oebps-package+xml"/></rootfiles></container>')
    temporary = path.with_suffix(".epub.tmp")
    with ZipFile(temporary, "w", ZIP_DEFLATED) as book:
        book.writestr("mimetype", "application/epub+zip", ZIP_STORED)
        book.writestr("META-INF/container.xml", container)
        book.writestr("EPUB/package.opf", package)
        for name, item in content.items():
            book.writestr(f"EPUB/{name}", item)
    temporary.replace(path)


def run(source_path, ground_truth_path, out, metrics_path):
    start = perf_counter()
    ground_truth = json.loads(ground_truth_path.read_text(encoding="utf-8"))
    document_hash = sha256(source_path.read_bytes()).hexdigest()
    book_ir = {"version": "0.1-spike", "source_sha256": document_hash, "pages": []}
    pages, names, epub_assets, raw_assets = {}, {}, {}, {}
    with pdf.open(source_path) as doc:
        require(not doc.is_encrypted, "Encrypted PDF is outside this benchmark")
        require(len(doc) == ground_truth["scan_page"], "Unexpected benchmark page count")
        bookmarks = doc.get_toc()
        title_map = {number: name for _, name, number in reversed(bookmarks)}
        title_map = dict(sorted(title_map.items()))
        book_ir["outline"] = bookmarks
        extraction_start = perf_counter()
        for number, page in enumerate(doc, 1):
            blocks = extract_page(page, number, raw_assets)
            for i, block in enumerate(blocks, 1):
                block.update(id=f"raw-{number}-{i}", page=number)
            book_ir["pages"].append({"page": number, "size": rectangle(page.rect)[2:], "blocks": blocks})
        extraction_time = perf_counter() - extraction_start
        assembly_start = perf_counter()
        textbook_pages = len(ground_truth["textbook_pdf_pages"])
        observations = []
        for number, page in enumerate(doc, 1):
            name = names[number] = f"page-{number:02}.xhtml"
            title = title_map.get(number, f"Source page {number}")
            source = book_ir["pages"][number - 1]
            if number == ground_truth["worksheet_page"]:
                markup, observations, coverage = worksheet(page, ground_truth, epub_assets)
                source["export_regions"] = coverage
            else:
                is_textbook = number <= textbook_pages
                if is_textbook:
                    source["edition_pdf_page"] = ground_truth["textbook_pdf_pages"][number - 1]
                    require(ATTRIBUTION in page.get_text(), f"Missing required credit on page {number}")
                else:
                    require(not page.get_text().strip(), "Scanned fixture unexpectedly has text")
                image = render_crop(page, page.rect, 2)
                name_in_zip = add_asset(epub_assets, f"page-{number:02}", "jpeg",
                                        image.tobytes("jpeg", jpg_quality=92))
                source["export_regions"] = [{"id": f"fallback-{number}", "page": number, "kind": "page_image",
                                             "bbox": rectangle(page.rect), "asset": name_in_zip}]
                markup = image_markup(name_in_zip, title, "page")
                if is_textbook:
                    markup += (f'<p class="credit">{escape(OPENSTAX)}. '
                               f'<a href="{BOOK_URL}">{escape(ATTRIBUTION)}</a></p>')
            page_break = (f'<span epub:type="pagebreak" role="doc-pagebreak" '
                          f'id="page-{number}" aria-label="{number}"/>')
            pages[name] = xhtml(title, page_break + markup)
        book_ir["worksheet_checks"] = observations
        book_ir["scan_text_layer_chars"] = len(doc[-1].get_text().strip())
        write_epub(out / "bookforge-phase1.epub", pages, names, title_map, epub_assets, document_hash)

    for name, data in {**raw_assets, **epub_assets}.items():
        target = out / "assets" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    (out / "bookir.json").write_text(json.dumps(book_ir, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stats = Counter(block["kind"] for page in book_ir["pages"] for block in page["blocks"])
    metrics = {
        "source_sha256": document_hash, "source_pages": len(pages),
        "textbook_pages": len(ground_truth["textbook_pdf_pages"]), "bookmark_count": len(bookmarks),
        "epub_nav_entries": len(title_map), "raw_blocks": dict(stats), "original_image_files": len(raw_assets),
        "worksheet_checks": observations, "scan_text_layer_chars": book_ir["scan_text_layer_chars"],
        "full_page_fallbacks": len(pages) - 1,
        "epub_bytes": (out / "bookforge-phase1.epub").stat().st_size,
        "extraction_s": round(extraction_time, 4), "assembly_and_write_s": round(perf_counter() - assembly_start, 4),
        "total_s": round(perf_counter() - start, 4), "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, default=Path("output/pdf/benchmark.pdf"))
    cli.add_argument("--ground-truth", type=Path, default=Path("output/ground-truth.json"))
    cli.add_argument("--out", type=Path, default=Path("output"))
    cli.add_argument("--metrics", type=Path, default=Path("evidence/baseline.json"))
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    args.metrics.parent.mkdir(parents=True, exist_ok=True)
    run(args.source, args.ground_truth, args.out, args.metrics)
