"""Read the index of a published BookForge EPUB without loading its images."""

from functools import lru_cache
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from bookforge.extract import digest_file

PAGE = re.compile(r"p([1-9][0-9]*)\.xhtml")


def _outline(node, pages, level=1):
    for entry in node.findall("{*}li"):
        link = entry.find("{*}a")
        href, _, anchor = link.get("href").partition("#")
        match = PAGE.fullmatch(href)
        if match and int(match[1]) in pages:
            yield {"title": "".join(link.itertext()), "page": int(match[1]), "target": anchor, "level": level}
        children = entry.find("{*}ol")
        if children is not None:
            yield from _outline(children, pages, level + 1)


def index_epub(path: Path, expected_hash: str):
    # The digest is checked once per published file and again if the file changes.
    stat = path.stat()
    return _read_index(path, expected_hash, stat.st_size, stat.st_mtime_ns, stat.st_ino)


@lru_cache(maxsize=64)
def _read_index(path, expected_hash, size, modified, inode):
    if digest_file(path) != expected_hash:
        raise ValueError("Published EPUB failed integrity check")
    with ZipFile(path) as archive:
        package = ET.fromstring(archive.read("EPUB/package.opf"))
        items = {item.get("id"): item for item in package.findall(".//{*}manifest/{*}item")}
        pages = {}
        for ref in package.findall(".//{*}spine/{*}itemref"):
            name = items[ref.get("idref")].get("href")
            match = PAGE.fullmatch(name)
            if match:
                pages[int(match[1])] = name
        types = {}
        cover = None
        for item in items.values():
            name, media = item.get("href"), item.get("media-type")
            if name.startswith("assets/") and media.startswith("image/"):
                types[name.removeprefix("assets/")] = media
                if "cover-image" in item.get("properties", "").split():
                    cover = name.removeprefix("assets/")
        nav = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        outline = list(_outline(nav.find(".//*[@id='toc']/{*}ol"), pages))
        css = archive.read("EPUB/book.css").decode("utf-8")
    return {"pages": pages, "outline": outline, "cover": cover, "assets": types, "css": css}

KINDLE_CSS = """
body { margin: 0 auto; padding: 0 12px; max-width: 42em; background: white;
       color: #151515; line-height: 1.5; }
nav { padding: 8px 0; text-align: center; border-bottom: 1px solid #777; }
nav a, nav span { display: inline-block; padding: .55em .6em; }
a { color: #151515; text-decoration: underline; }
h1 { font-size: 1.3em; }
.kindle-book { border-bottom: 1px solid #bbb; padding: .8em 0; }
.kindle-book h2 { font-size: 1.08em; margin: 0 0 .4em; }
.kindle-actions a { display: inline-block; padding: .45em .6em; margin-right: .45em; border: 1px solid #777; }
.kindle-outline { padding-left: 0; list-style: none; }
.kindle-outline a { display: inline-block; padding: .3em 0; }
main .page-layout { display: block; min-height: 0; padding: 0; }
main .page-band, main .survey-pair { display: block; }
main .page-band[data-align="center"] { text-align: center; }
main .page-band[data-align="right"] { text-align: right; }
main .page-band[data-footer-start] > .page-lane { display: inline-block; margin-left: .25em; }
main .page-band > .picture-lane { width: auto !important; }
main .picture-lane figure { overflow: visible; }
main img { max-width: 100% !important; height: auto !important; }
"""
