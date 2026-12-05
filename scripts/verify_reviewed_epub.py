"""Check every reading page, navigation link, and source crop of a reviewed EPUB."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf

from bookforge.convert import read_revision
from bookforge.epub import epub_style, page_xhtml
from bookforge.layout_settings import LayoutSettings
from bookforge.review import review_chain


def verify(job_dir, bundle_dir, settings):
    bundle = json.loads((bundle_dir / "manifest.json").read_bytes())
    book, _ = read_revision(job_dir, bundle["revision"])
    review = json.loads((job_dir / "whole-book-review.json").read_bytes())
    history = review_chain(job_dir, book.revision)
    # Follow subsequent rescans and source-bound replacement crops back to the batch review.
    crops_by_page = {int(number): {crop["block"]: crop for crop in patch.get("source_crops", [])}
                     for number, patch in review["patch"].items()}
    followups = []
    while history and history[-1]["parent"] != review["parent"]:
        record = history[-1]
        text_review = record.get("pages") and all(not change["preserved"] and not change["omitted"] and not change["blank"]
                                                   for change in record["pages"].values())
        if not ("scan_revision" in record or record.get("source_crops") or record.get("page_crops") or text_review):
            break
        followups.append(history.pop())
    for record in reversed(followups):
        later_crops = record.get("page_crops", {})
        if record.get("source_crops"):
            later_crops = {record["page"]: record["source_crops"]}
        for number, additions in later_crops.items():
            page_crops = crops_by_page.setdefault(int(number), {})
            for crop in additions:
                if not crop.get("block") or not crop.get("bbox"):
                    raise ValueError("Cannot verify a later crop without its target and PDF rectangle")
                page_crops[crop["block"]] = {**page_crops.get(crop["block"], {}), **crop}
    if review["source"] != book.source_sha256 or not history or review["parent"] != history[-1]["parent"]:
        raise ValueError("Review does not correspond to the original PDF and parent revision")
    pages = {}
    crops = 0
    with ZipFile(bundle_dir / "book.epub") as archive, pdf.open(job_dir / "source.pdf") as original:
        if archive.read("EPUB/book.css") != epub_style(settings).encode():
            raise ValueError("Layout settings differ from the export")
        package = ET.fromstring(archive.read("EPUB/package.opf"))
        names = {item.get("id"): item.get("href") for item in package.findall(".//{*}manifest/{*}item")}
        spine = [names[item.get("idref")] for item in package.findall(".//{*}spine/{*}itemref")]
        if spine != [f"p{page.number}.xhtml" for page in book.pages if not page.excluded]:
            raise ValueError("EPUB spine differs from the reviewed PDF page sequence")
        for page in book.pages:
            name = f"p{page.number}.xhtml"
            internal = "EPUB/" + name
            if page.excluded:
                if internal in archive.namelist():
                    raise ValueError(f"Excluded page in reading order: {name}")
                continue
            content = archive.read(internal)
            if content != page_xhtml(book, page, layout=settings).encode():
                raise ValueError(f"Export differs from preview: {name}")
            doc = ET.fromstring(content)
            identifiers = [node.get("id") for node in doc.iter() if node.get("id")]
            pages[name] = set(identifiers)
            if len(identifiers) != len(pages[name]):
                raise ValueError(f"Duplicate anchor: {name}")
            for crop in crops_by_page.get(page.number, {}).values():
                img = doc.find(f".//*[@id='{crop['block']}']/{{*}}img")
                if img is None or pages[name].intersection(crop.get("cover", ())):
                    raise ValueError(f"Invalid source crop in {name}: {crop['block']}")
                pix = original[page.number - 1].get_pixmap(
                    clip=pdf.Rect(crop["bbox"]), dpi=216, colorspace=pdf.csRGB, alpha=False)
                if sha256(pix.tobytes("png")).digest() != sha256(archive.read("EPUB/" + img.get("src"))).digest():
                    raise ValueError(f"Source crop differs from original: {crop['block']}")
                crops += 1
        toc = ET.fromstring(archive.read("EPUB/nav.xhtml")).find(".//*[@id='toc']")
        links = toc.findall(".//{*}a")
        for link in links:
            file, _, anchor = link.get("href").partition("#")
            if file not in pages or (anchor and anchor not in pages[file]):
                raise ValueError(f"Unresolved navigation target: {link.get('href')}")
    return {"revision": book.revision, "reading_pages": len(pages), "verified_crops": crops, "toc_links": len(links)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_dir", type=Path)
    parser.add_argument("bundle_dir", type=Path)
    parser.add_argument("layout_json", type=Path, help="Saved response from /api/layout-settings")
    args = parser.parse_args()
    settings = LayoutSettings.model_validate(json.loads(args.layout_json.read_bytes())["values"])
    print(json.dumps(verify(args.job_dir, args.bundle_dir, settings), indent=2))
