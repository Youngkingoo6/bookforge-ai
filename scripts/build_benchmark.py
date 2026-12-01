"""Prepare a pinned open textbook excerpt and two independently annotated pages."""

import hashlib
import io
import json
from pathlib import Path

import pymupdf as pdf
from PIL import Image

SOURCE_SHA = "baaa1f5ceef30bb30efbd192375ad6ae89e3baa8ac195ae081542971f3a4343a"
SOURCE_URL = (
    "https://d3bxy9euw4e147.cloudfront.net/oscms-prodcms/media/documents/"
    "UniversityPhysicsVolume1-LR.pdf"
)
BOOK_URL = "https://openstax.org/details/books/university-physics-volume-1"
ATTRIBUTION = f"Download for free at {BOOK_URL}."
PAGES = [*range(17, 33), *range(53, 61)]
SOURCE = Path(".cache/openstax-physics.pdf")
OUTPUT = Path("output")


def build_fixture(book):
    page = book.new_page(width=612, height=792)
    labels = [
        ("section", "Controlled mechanics worksheet", (55, 52, 555, 83)),
        ("text", "Measure the distance before estimating velocity.", (55, 85, 290, 125)),
        ("text", "Record the time after measuring the distance.", (320, 85, 558, 125)),
    ]
    regions = []
    for kind, content, bounds in labels:
        page.insert_text((bounds[0] + 1, bounds[1] + 19), content,
                         fontsize=20 if kind == "section" else 10)
        regions.append({"kind": kind, "expected": content, "bbox": bounds})

    chinese = "速度等于位移除以时间。"
    bounds = (55, 125, 558, 162)
    page.insert_font(fontname="fixture-cjk", fontbuffer=pdf.Font("china-s").buffer)
    page.insert_text((bounds[0] + 1, bounds[1] + 19), chinese,
                     fontsize=13, fontname="fixture-cjk")
    regions.append({"kind": "text", "expected": chinese, "bbox": bounds, "lang": "zh-Hans"})

    image = Image.new("RGB", (180, 105))
    image.putdata([(x, y * 2, 145) for y in range(105) for x in range(180)])
    encoded = io.BytesIO()
    image.save(encoded, format="JPEG", quality=93)
    bounds = (55, 172, 235, 277)
    page.insert_image(bounds, stream=encoded.getvalue())
    regions.append({"kind": "image", "bbox": bounds,
                    "expected_sha256": hashlib.sha256(encoded.getvalue()).hexdigest()})

    bounds = (315, 170, 556, 284)
    page.draw_polyline([(330, 270), (330, 183), (518, 183)], color=(0, .3, .5), width=2)
    page.draw_polyline([(344, 255), (405, 226), (497, 199)], color=(.6, .17, .05), width=2)
    regions.append({"kind": "vector", "bbox": bounds, "expected_paths": 2})

    bounds = (55, 300, 275, 385)
    regions.append({"kind": "formula", "bbox": bounds, "latex": r"v = \frac{x}{t}"})
    page.insert_text((64, 349), "v =", fontsize=18)
    page.insert_text((105, 333), "x", fontsize=14)
    page.insert_text((105, 363), "t", fontsize=14)
    page.draw_line((98, 342), (127, 342), width=1)

    bounds = (54, 406, 556, 510)
    cells = [["Trial", "Distance", "Time"], ["A", "12 m", "3 s"], ["B", "15 m", "5 s"]]
    for i in range(4):
        page.draw_line((55 + i * 166, 410), (55 + i * 166, 500))
        page.draw_line((55, 410 + i * 30), (553, 410 + i * 30))
    for row, values in enumerate(cells):
        for column, value in enumerate(values):
            page.insert_text((63 + column * 166, 430 + row * 30), value, fontsize=12)
    regions.append({"kind": "table", "bbox": bounds, "expected": cells})

    bounds = (54, 546, 556, 659)
    page.draw_rect((55, 548, 553, 650))
    page.draw_line((55, 582), (553, 582))
    page.draw_line((55, 616), (553, 616))
    page.draw_line((300, 582), (300, 650))
    page.insert_text((63, 571), "Average over repeated trials", fontsize=12)
    page.insert_text((63, 605), "Trial A", fontsize=12)
    page.insert_text((310, 605), "4 m/s", fontsize=12)
    page.insert_text((63, 638), "Trial B", fontsize=12)
    page.insert_text((310, 638), "3 m/s", fontsize=12)
    regions.append({"kind": "table", "bbox": bounds, "requires_merged_cells": True})

    with pdf.open() as original:
        scan = original.new_page(width=612, height=792)
        scan.insert_text((56, 75), "Scanned observation sheet", fontsize=22)
        scan.insert_text((56, 112), "A cart rolls five metres in two seconds.", fontsize=16)
        scan.insert_text((56, 140), "Report the measured values before computing the result.", fontsize=16)
        scan_image = scan.get_pixmap(matrix=pdf.Matrix(1.5, 1.5)).tobytes("png")
    scan_page = book.new_page(width=612, height=792)
    scan_page.insert_image(scan_page.rect, stream=scan_image)
    return regions


def main():
    with SOURCE.open("rb") as original:
        if hashlib.file_digest(original, "sha256").hexdigest() != SOURCE_SHA:
            raise ValueError("OpenStax PDF does not match the pinned edition")
    (OUTPUT / "pdf").mkdir(parents=True, exist_ok=True)
    with pdf.open(SOURCE) as source, pdf.open() as benchmark:
        if source.is_encrypted:
            raise ValueError("Encrypted PDF is outside this benchmark")
        for p in PAGES:
            benchmark.insert_pdf(source, from_page=p - 1, to_page=p - 1, links=False)
            page = benchmark[-1]
            page.insert_text((55, page.rect.height - 8), ATTRIBUTION, fontsize=7.5)

        regions = build_fixture(benchmark)
        toc = [[level, name, PAGES.index(number) + 1]
               for level, name, number in source.get_toc() if number in PAGES]
        toc.extend([[1, "Controlled mechanics worksheet", 25],
                    [1, "Scanned observation sheet", 26]])
        benchmark.set_toc(toc)
        # Write explicit Unicode strings so PDFDocEncoding cannot reinterpret NBSP as €.
        for xref, (_, title, _) in zip(benchmark.get_outline_xrefs(), toc, strict=True):
            encoded = title.encode("utf-16-be").hex()
            benchmark.xref_set_key(xref, "Title", f"<FEFF{encoded}>")
        benchmark.set_metadata({"title": "BookForge Phase 1 benchmark",
                                "author": "Samuel J. Ling; Jeff Sanny; William Moebs; BookForge",
                                "subject": "OpenStax University Physics Volume 1 excerpt and controlled fixtures"})
        benchmark.subset_fonts()
        benchmark.save(OUTPUT / "pdf/benchmark.pdf", garbage=4, deflate=True, no_new_id=True)
    ground_truth = {
        "edition_url": SOURCE_URL, "edition_sha256": SOURCE_SHA,
        "textbook_pdf_pages": PAGES, "worksheet_page": 25, "scan_page": 26,
        "worksheet": regions,
        "scan_expected": [
            "Scanned observation sheet",
            "A cart rolls five metres in two seconds.",
            "Report the measured values before computing the result.",
        ],
    }
    (OUTPUT / "ground-truth.json").write_text(
        json.dumps(ground_truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
