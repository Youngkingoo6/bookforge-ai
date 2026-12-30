"""Recover broken inline EPUB 2 contents links from the book's own NCX."""

from collections import defaultdict
from copy import copy
import posixpath
import re
import shutil
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .system_settings import MIB


def broken_links(report, source):
    """Only accept a complete EPUBCheck report with a single kind of error."""
    count = re.search(r"^Messages: 0 fatals / (\d+) errors? / 0 warnings /", report, re.M)
    if not count:
        return []
    locations = re.findall(r"^ERROR\(RSC-012\): " + re.escape(str(source)) +
                           r"/(.+?)\((\d+),(\d+)\): Fragment identifier is not defined\.$", report, re.M)
    return locations if len(locations) == int(count[1]) else []


def _xml(book, path):
    # Only handle small UTF-8 documents without DTDs or base URI overrides.
    if book.getinfo(path).file_size > 8 * MIB:
        raise ValueError
    text = book.read(path).decode("utf-8")
    if "<!DOCTYPE" in text or "<!ENTITY" in text or "\0" in text:
        raise ValueError
    root = ET.fromstring(text)
    if (root.find(".//{*}base") is not None or
            any("{http://www.w3.org/XML/1998/namespace}base" in node.attrib for node in root.iter())):
        raise ValueError
    return text, root


def _resolve(base, path):
    if not path or path.startswith("/") or any(c in path for c in ":\\%?#"):
        raise ValueError
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
    if resolved.startswith("../"):
        raise ValueError
    return resolved


def _label(node):
    # Normalize for comparison only. Some NCX labels end with a footnote marker.
    text = unicodedata.normalize("NFKC", "".join(node.itertext()))
    return re.sub(r"\[\d+\]$", "", "".join(text.split()))


def _navigation(book):
    _, container = _xml(book, "META-INF/container.xml")
    rootfile, = container.findall("./{*}rootfiles/{*}rootfile")
    package = rootfile.attrib["full-path"]
    _, opf = _xml(book, package)
    spine, = opf.findall("{*}spine")
    ncx, = [item for item in opf.findall("./{*}manifest/{*}item")
            if item.get("media-type") == "application/x-dtbncx+xml" and item.get("id") == spine.attrib["toc"]]
    path = _resolve(package, ncx.attrib["href"])
    _, index = _xml(book, path)
    targets = defaultdict(list)
    for point in index.findall("./{*}navMap//{*}navPoint"):
        label, = point.findall("./{*}navLabel/{*}text")
        content, = point.findall("{*}content")
        file, marker, _ = content.attrib["src"].partition("#")
        targets[_resolve(path, file), _label(label)].append(marker)
    return targets


def _correct_page(book, page, positions):
    text, root = _xml(book, page)
    labels = defaultdict(list)
    for link in root.findall(".//{http://www.w3.org/1999/xhtml}a[@href]"):
        labels[link.attrib["href"]].append(_label(link))
    navigation = _navigation(book)
    lines = text.splitlines(keepends=True)
    # Work backwards so multiple links on a line retain their original columns.
    # Patch the href bytes only, never reserialize the document or its text.
    for row, column in sorted(positions, reverse=True):
        if not (1 <= row <= len(lines) and 1 < column <= len(lines[row - 1]) + 1):
            raise ValueError
        line = lines[row - 1]
        end = column - 1  # EPUBCheck uses the 1-based position after the start tag.
        start = line.rfind("<", 0, end)
        tag = line[start:end]
        if not re.fullmatch(r"<a\s[^<>]*>", tag):
            raise ValueError
        attr, = re.finditer(r"""\shref\s*=\s*(["'])([^"'#\s]+)(#[^"'#\s]+)\1""", tag)
        file, fragment = attr.group(2, 3)
        label, = labels[file + fragment]
        target = _resolve(page, file)
        # A unique NCX entry with the same title must explicitly point at
        # this document's start. Never guess at destinations inside a chapter.
        if not label or target == page or navigation[target, label] != [""]:
            raise ValueError
        book.getinfo(target)
        lines[row - 1] = line[:start + attr.start(3)] + line[start + attr.end(3):]
    return "".join(lines).encode("utf-8")


def repair_toc(source, locations, destination):
    """Build a separate candidate only when every reported link is resolved."""
    pages = defaultdict(list)
    for page, row, column in locations:
        pages[page].append((int(row), int(column)))
    # Limit automatic repair to one contents page, never multiple body chapters.
    if len(pages) != 1:
        return False
    page, positions = pages.popitem()
    with ZipFile(source) as book:
        try:
            corrected = _correct_page(book, page, positions)
        except (ValueError, KeyError, BadZipFile, ET.ParseError):
            return False
        with ZipFile(destination, "w") as output:
            output.comment = book.comment
            for item in book.infolist():
                if item.filename == page:
                    output.writestr(copy(item), corrected)
                else:
                    with book.open(item) as reader, output.open(copy(item), "w") as writer:
                        shutil.copyfileobj(reader, writer)
    return True
