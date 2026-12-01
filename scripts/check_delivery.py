"""Verify benchmark integrity and inspect the Calibre conversion round trip."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urldefrag
from xml.etree import ElementTree as XML
from zipfile import ZipFile

import pymupdf as pdf

from build_benchmark import ATTRIBUTION, SOURCE, SOURCE_SHA
from run_baseline import XHTML, require, render_crop

NS = {"x": XHTML}
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"


def verify_source(path, ground_truth):
    pages = ground_truth["textbook_pdf_pages"]
    with SOURCE.open("rb") as stream:
        require(sha256(stream.read()).hexdigest() == SOURCE_SHA, "Original textbook SHA-256 mismatch")
    with pdf.open(SOURCE) as original, pdf.open(path) as benchmark:
        page_map = {page: number for number, page in enumerate(pages, 1)}
        outline = [[level, title, page_map[page]]
                   for level, title, page in original.get_toc() if page in page_map]
        worksheet_title = next(region["expected"] for region in ground_truth["worksheet"]
                               if region["kind"] == "section")
        outline.extend([[1, worksheet_title, ground_truth["worksheet_page"]],
                        [1, ground_truth["scan_expected"][0], ground_truth["scan_page"]]])
        require(benchmark.get_toc() == outline, "Benchmark PDF changed original bookmark labels or targets")
        for number, edition_page in enumerate(pages, 1):
            a, b = original[edition_page - 1], benchmark[number - 1]
            require(a.get_text() + ATTRIBUTION + "\n" == b.get_text(),
                    f"OpenStax native text and required credit differ on benchmark page {number}")
            clip = pdf.Rect(a.rect)
            clip.y1 -= 18
            require(a.get_pixmap(clip=clip).samples == b.get_pixmap(clip=clip).samples,
                    f"OpenStax body pixels differ on benchmark page {number}")
    return outline


def verify_epub(book_path, source_path, ir, ground_truth, outline):
    with ZipFile(book_path) as book, pdf.open(source_path) as source:
        require(book.testzip() is None, "EPUB archive checksum failed")
        nav = XML.fromstring(book.read("EPUB/nav.xhtml"))
        toc = nav.findall(".//x:nav[@id='toc']//x:a", NS)
        expected_toc = [(title, f"page-{page:02}.xhtml") for _, title, page in outline]
        actual_toc = [("".join(item.itertext()), item.get("href")) for item in toc]
        require(actual_toc == expected_toc, "EPUB changed source bookmark labels or targets")
        require(ir["outline"] == outline, "BookIR changed source bookmark labels or targets")
        page_list = nav.findall(".//x:nav[@id='pages']//x:a", NS)
        require(len(page_list) == len(source), "The EPUB page navigation omits source pages")
        count = 0
        for page, manifest_page, nav_link in zip(source, ir["pages"], page_list, strict=True):
            number = page.number + 1
            name = f"page-{number:02}.xhtml"
            require(nav_link.attrib["href"] == f"{name}#page-{number}", f"Bad page-list target for {number}")
            section = XML.fromstring(book.read(f"EPUB/{name}"))
            images = section.findall(".//x:img", NS)
            rendered = [entry["asset"] for entry in manifest_page["export_regions"] if "asset" in entry]
            require([image.attrib["src"] for image in images] == rendered,
                    f"Image placement differs from BookIR on page {number}")
            for locator in manifest_page["export_regions"]:
                bounds = pdf.Rect(locator["bbox"])
                require(locator["page"] == number and not bounds.is_empty and page.rect.contains(bounds),
                        f"Invalid source locator on page {number}")
                if locator["kind"] == "page_image":
                    reference = render_crop(page, page.rect, 2).tobytes("jpeg", jpg_quality=92)
                    require(reference == book.read("EPUB/" + locator["asset"]),
                            f"Page image mismatch on page {number}")
                    count += 1
                if locator.get("representation") == "region_image":
                    reference = render_crop(page, bounds, 3).tobytes("png")
                    require(reference == book.read("EPUB/" + locator["asset"]),
                            f"Region image mismatch on page {number}")
            if number <= len(ground_truth["textbook_pdf_pages"]):
                require(ATTRIBUTION in "".join(section.itertext()),
                        f"Missing EPUB attribution on page {number}")
        return {"epub_bookmarks_exact": len(toc), "source_page_links": len(page_list),
                "full_page_images_verified": count}


def verify_calibre(roundtrip, ground_truth, outline):
    with ZipFile(roundtrip) as book:
        documents = [XML.fromstring(book.read(name)) for name in book.namelist()
                     if name.startswith("text/") and name.endswith(".html")]
        worksheet = next(root for root in documents if "Controlled mechanics worksheet" in
                         (root.findtext(".//x:title", namespaces=NS) or ""))
        text = "".join(worksheet.itertext())
        expected_text = [region["expected"] for region in ground_truth["worksheet"]
                         if region["kind"] in ("section", "text")]
        require(all(line in text for line in expected_text), "Calibre round trip lost worksheet text")
        expected_cells = next(region["expected"] for region in ground_truth["worksheet"] if "expected" in region
                              and region["kind"] == "table")
        actual = [["".join(cell.itertext()).strip() for cell in row]
                  for row in worksheet.findall(".//x:table//x:tr", NS)]
        require(actual == expected_cells, "Calibre round trip changed worksheet table cells")
        required_alt = {"Color reference swatch", "Two vector polylines from the worksheet",
                        "Original equation", "Original table with a merged header"}
        images = worksheet.findall(".//x:img", NS)
        require({img.attrib.get("alt") for img in images} == required_alt,
                "Calibre round trip changed worksheet images")
        types = Counter(img.attrib["src"].rsplit(".", 1)[-1] for img in images)
        text_images = sum(img.attrib.get("class") == "page"
                          for doc in documents for img in doc.findall(".//x:img", NS))
        require(text_images == ground_truth["scan_page"] - 1, "Calibre round trip lost full-page images")
        ncx = XML.fromstring(book.read("toc.ncx"))
        points = ncx.findall(f".//{NCX}navPoint")
        expected_labels = [" ".join(title.split()) for _, title, _ in outline]
        actual_labels = [" ".join((point.findtext(f"{NCX}navLabel/{NCX}text") or "").split())
                         for point in points]
        require(actual_labels == expected_labels, "Calibre round trip changed TOC labels")
        for point, (_, title, page) in zip(points, outline, strict=True):
            target, fragment = urldefrag(point.find(f"{NCX}content").attrib["src"])
            root = XML.fromstring(book.read(target))
            require(root.find(f".//*[@id='page-{page}']") is not None
                    and (not fragment or root.find(f".//*[@id='{fragment}']") is not None),
                    f"Calibre round trip changed TOC destination for {title!r}")
        return {"cells_exact": sum(map(len, expected_cells)), "worksheet_text_lines_exact": len(expected_text),
                "full_page_images_present": text_images, "worksheet_image_types": dict(types),
                "ncx_entries_with_matching_labels_and_targets": len(points)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--roundtrip", type=Path, default=Path(".cache/azw3-roundtrip.epub"))
    args = cli.parse_args()
    source = Path("output/pdf/benchmark.pdf")
    ground_truth = json.loads(Path("output/ground-truth.json").read_text(encoding="utf-8"))
    ir = json.loads(Path("output/bookir.json").read_text(encoding="utf-8"))
    require(sha256(source.read_bytes()).hexdigest() == ir["source_sha256"],
            "BookIR provenance hash differs from current benchmark")
    outline = verify_source(source, ground_truth)
    results = {"openstax_pages_text_exact_and_body_pixels_equal": len(ground_truth["textbook_pdf_pages"]),
               "pdf_bookmarks_exact": len(outline)}
    results.update(verify_epub(Path("output/bookforge-phase1.epub"), source, ir, ground_truth, outline))
    results["calibre_roundtrip"] = verify_calibre(args.roundtrip, ground_truth, outline)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
