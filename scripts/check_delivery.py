"""Verify benchmark integrity and inspect the Calibre conversion round trip."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as XML
from zipfile import ZipFile

import pymupdf as pdf

from build_benchmark import ATTRIBUTION, SOURCE, SOURCE_SHA
from run_baseline import XHTML, require, render_crop

NS = {"x": XHTML}
NCX = "{http://www.daisy.org/z3986/2005/ncx/}"


def verify_source(path, pages):
    with SOURCE.open("rb") as stream:
        require(sha256(stream.read()).hexdigest() == SOURCE_SHA, "Original textbook SHA-256 mismatch")
    with pdf.open(SOURCE) as original, pdf.open(path) as benchmark:
        for number, edition_page in enumerate(pages, 1):
            a, b = original[edition_page - 1], benchmark[number - 1]
            require(a.get_text() + ATTRIBUTION + "\n" == b.get_text(),
                    f"OpenStax native text and required credit differ on benchmark page {number}")
            clip = pdf.Rect(a.rect)
            clip.y1 -= 18
            require(a.get_pixmap(clip=clip).samples == b.get_pixmap(clip=clip).samples,
                    f"OpenStax body pixels differ on benchmark page {number}")
    return len(pages)


def verify_epub(book_path, source_path, ir, ground_truth):
    with ZipFile(book_path) as book, pdf.open(source_path) as source:
        require(book.testzip() is None, "EPUB archive checksum failed")
        nav = XML.fromstring(book.read("EPUB/nav.xhtml"))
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
        return {"source_page_links": len(page_list), "full_page_images_verified": count}


def verify_calibre(roundtrip, ground_truth):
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
        return {"cells_exact": sum(map(len, expected_cells)), "worksheet_text_lines_exact": len(expected_text),
                "full_page_images_present": text_images, "worksheet_image_types": dict(types),
                "ncx_entries": len(ncx.findall(f".//{NCX}navPoint"))}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--roundtrip", type=Path, default=Path(".cache/azw3-roundtrip.epub"))
    args = cli.parse_args()
    source = Path("output/pdf/benchmark.pdf")
    ground_truth = json.loads(Path("output/ground-truth.json").read_text(encoding="utf-8"))
    ir = json.loads(Path("output/bookir.json").read_text(encoding="utf-8"))
    require(sha256(source.read_bytes()).hexdigest() == ir["source_sha256"],
            "BookIR provenance hash differs from current benchmark")
    results = {"openstax_pages_text_exact_and_body_pixels_equal": verify_source(
        source, ground_truth["textbook_pdf_pages"])}
    results.update(verify_epub(Path("output/bookforge-phase1.epub"), source, ir, ground_truth))
    results["calibre_roundtrip"] = verify_calibre(args.roundtrip, ground_truth)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
