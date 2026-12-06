"""Serve the published BookForge book as a read-only LAN website."""

from argparse import ArgumentParser
from functools import partial
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile

CSS = b"""
body { max-width: 42em; margin: 0 auto; padding: 0 .65em; color: #121212; background: #fff;
       font: 100%/1.55 serif; }
.reader-menu { text-align: center; border-bottom: 1px solid #777; margin: 0 0 .75em; }
.reader-bottom { border-top: 1px solid #777; border-bottom: 0; margin: .85em 0 .4em; }
.reader-menu a, .reader-menu span { display: inline-block; min-width: 3.2em; padding: .65em .12em; }
.reader-menu span { color: #666; }
.reader-toc a { display: inline-block; padding: .45em 0; color: #121212; text-decoration: underline; }
.reader-toc ol { list-style: none; padding-left: 1em; margin: 0; }
.reader-toc > ol { padding-left: 0; }
.reader-toc h1 { font-size: 1.4em; }
body:not(.reader-preview) img { max-width: 100%; height: auto; }
body.reader-preview { max-width: none; margin: 0; padding: 0; }
.reader-page-meta { text-align: center; font-size: .88em; margin: .25em 0; }
.reader-page-meta a, .reader-toc .reader-switch { display: inline-block; padding: .75em .45em; }
.reader-toc .reader-switch { margin-left: .65em; }
.reader-toc .reader-download { display: inline-block; padding: .75em 1em; margin-bottom: .5em;
                              border: 1px solid #121212; background: #121212; color: #fff; }
a:focus { outline: 2px solid #111; }
"""

DOWNLOAD_PATH = "/download/BookForge.azw3"
DOWNLOAD_TYPE = "application/x-mobipocket-ebook"

PAGE_ID = re.compile(r"^page-(\d+)$")
RESOURCE_TYPES = {"text/css", "image/jpeg", "image/png", "image/gif", "image/svg+xml",
                  "font/ttf", "font/otf", "application/vnd.ms-opentype"}


def item_url(name):
    return "/" + quote(name, safe="/")


def document(title, content, *, styles=(), body_class="", body_style="", preview=False):
    links = ['<link rel="stylesheet" href="' + escape(style) + '">' for style in (*styles, "/reader.css")]
    root_style = ' style="font-size:13px"' if preview else ""
    body_style_attr = f' style="{escape(body_style)}"' if body_style else ""
    return (f'<!doctype html><html lang="zh-CN"{root_style}><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)}</title>{"".join(links)}</head>'
            f'<body class="{escape(body_class)}"{body_style_attr}>{content}</body></html>').encode()


def navigation(previous, following, toc_url, *, bottom=False):
    prev = f'<a href="{item_url(previous)}" rel="prev">上一页</a>' if previous else '<span>上一页</span>'
    next_ = f'<a href="{item_url(following)}" rel="next">下一页</a>' if following else '<span>下一页</span>'
    classes = "reader-menu reader-bottom" if bottom else "reader-menu"
    return f'<div class="{classes}" role="navigation">{prev} <a href="{toc_url}">目录</a> {next_}</div>'


def toc_entries(parent, targets, prefix, *, preview=False):
    entries = []
    for node in parent.findall("{*}li" if preview else "{*}navPoint"):
        if preview:
            item = node.find("{*}a")
            label, href = "".join(item.itertext()), item.get("href")
            children = node.find("{*}ol")
        else:
            label, href = node.findtext("{*}navLabel/{*}text"), node.find("{*}content").get("src")
            children = node
        resource, sep, anchor = unquote(href).partition("#")
        if resource not in targets or (anchor and anchor not in targets[resource]):
            raise ValueError(f"Invalid directory target: {resource}{sep}{anchor}")
        link = item_url(prefix + resource) + (sep + quote(anchor) if sep else "")
        nested = toc_entries(children, targets, prefix, preview=preview) if children is not None else ""
        entries.append(f'<li><a href="{link}">{escape(label)}</a>{nested}</li>')
    return "<ol>" + "".join(entries) + "</ol>" if entries else ""


def build_site(directory, *, preview=False, alternate=None):
    prefix = "preview/" if preview else ""
    toc_url = "/kindle/" if alternate and not preview else "/"
    other_toc = ("/kindle/" if preview else "/") if alternate else ""
    other_label = "Kindle 兼容排版" if preview else "工作台预览排版"
    package = ElementTree.parse(directory / ("package.opf" if preview else "metadata.opf"))
    title = package.findtext(".//{*}title")
    items = {node.get("id"): (node.get("href"), node.get("media-type"))
             for node in package.findall(".//{*}manifest/{*}item")}
    resources = {item_url(prefix + name): (kind, directory / name)
                 for name, kind in items.values() if kind in RESOURCE_TYPES}
    css = {name for name, kind in items.values() if kind == "text/css"}
    pages = []
    targets = {}
    for item in package.findall(".//{*}spine/{*}itemref"):
        name, kind = items[item.get("idref")]
        if kind != "application/xhtml+xml":
            continue
        source = (directory / name).read_text(encoding="utf-8")
        root = ElementTree.fromstring(source.strip())
        body = root.find("{*}body")
        ids = {node.get("id") for node in body.iter() if node.get("id")}
        page = next((i[5:] for i in ids if PAGE_ID.fullmatch(i)), None)
        if page is None:
            continue
        # Keep the original body markup, especially inline anchors and image attributes.
        body_html = re.search(r"<body\b[^>]*>(.*?)</body>", source, re.DOTALL).group(1)
        links = []
        for link in root.findall("{*}head/{*}link[@rel='stylesheet']"):
            href = link.get("href")
            resolved = (directory / PurePosixPath(name).parent / href).resolve().relative_to(directory).as_posix()
            if resolved in css:
                links.append(item_url(prefix + resolved))
        pages.append((prefix + name, body, page, body_html, links))
        targets[name] = ids

    if not pages:
        raise ValueError("No BookForge reading pages found")
    if preview:
        toc = ElementTree.parse(directory / "nav.xhtml").find(".//*[@id='toc']/{*}ol")
    else:
        toc = ElementTree.parse(directory / "toc.ncx").find(".//{*}navMap")
    directory_items = toc_entries(toc, targets, prefix, preview=preview)
    opening = (f'<div><a class="reader-download" href="{DOWNLOAD_PATH}">下载 Kindle 版（AZW3）</a></div>'
               f'<a href="{item_url(pages[0][0])}">从封面开始</a>')
    if other_toc:
        opening += f'<a class="reader-switch" href="{other_toc}">{other_label}</a>'
    files = {
        toc_url: ("text/html; charset=utf-8", document(
            title, f'<div class="reader-toc"><h1>{escape(title)}</h1>{opening}{directory_items}</div>')),
        "/reader.css": ("text/css; charset=utf-8", CSS),
        **resources,
    }
    for index, (name, body, page, content, links) in enumerate(pages):
        previous = pages[index - 1][0] if index else None
        following = pages[index + 1][0] if index + 1 < len(pages) else None
        change_layout = ""
        if alternate and page in alternate:
            change_layout = f' · <a href="{item_url(alternate[page])}">{other_label}</a>'
        label = f'<p class="reader-page-meta">PDF 第 {page} 页{change_layout}</p>'
        html = navigation(previous, following, toc_url) + label + content + navigation(previous, following, toc_url, bottom=True)
        body_class = "reader-preview" if preview else body.get("class", "")
        files[item_url(name)] = ("text/html; charset=utf-8",
                                 document(title, html, styles=links, body_class=body_class,
                                          body_style=body.get("style", ""), preview=preview))
    return files, {page: name for name, _, page, _, _ in pages}


def download_range(header, size):
    """Return inclusive byte bounds for a single range, or None for a full response."""
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if not first:
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
    if start > end:
        raise ValueError("Range not satisfiable")
    return start, end


class ReaderHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, files, network, allowed_host, **kwargs):
        self.files, self.network, self.allowed_host = files, network, allowed_host
        super().__init__(*args, **kwargs)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if IPv4Address(self.client_address[0]) not in self.network:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if self.headers.get("Host") != self.allowed_host:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        path = urlsplit(self.path).path
        entry = self.files.get(path)
        if entry is None:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        media, data = entry
        size = len(data) if isinstance(data, bytes) else data.stat().st_size
        download = path == DOWNLOAD_PATH
        bounds = None
        if download and self.command == "GET" and not self.headers.get("If-Range"):
            try:
                bounds = download_range(self.headers.get("Range"), size)
            except ValueError:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        start, end = bounds if bounds else (0, size - 1)
        length = end - start + 1
        self.send_response(HTTPStatus.PARTIAL_CONTENT if bounds else HTTPStatus.OK)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(length))
        if download:
            self.send_header("Content-Disposition", 'attachment; filename="BookForge.azw3"')
            self.send_header("Accept-Ranges", "bytes")
        if bounds:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store" if media.startswith("text/html") else "private, max-age=600")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            if isinstance(data, bytes):
                self.wfile.write(data)
            else:
                with data.open("rb") as stream:
                    if bounds:
                        stream.seek(start)
                        remaining = length
                        while remaining:
                            block = stream.read(min(remaining, 64 * 1024))
                            if not block:
                                break
                            self.wfile.write(block)
                            remaining -= len(block)
                    else:
                        shutil.copyfileobj(stream, self.wfile)
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("azw3", type=Path, help="Published BookForge AZW3")
    parser.add_argument("--epub", type=Path, help="Matching published BookForge EPUB for preview layout")
    parser.add_argument("--bind", type=IPv4Address, default=IPv4Address("127.0.0.1"))
    parser.add_argument("--lan", type=IPv4Network, default=IPv4Network("127.0.0.0/8"))
    parser.add_argument("--port", type=int, default=18089)
    args = parser.parse_args()
    if args.bind not in args.lan or not any(args.lan.subnet_of(IPv4Network(network)) for network in
                                           ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")):
        parser.error("Choose a concrete address on a private LAN")
    with TemporaryDirectory(prefix="bookforge-reader-") as temp:
        directory = Path(temp) / "book"
        subprocess.run(["calibre-debug", "-x", str(args.azw3.resolve()), str(directory)],
                       check=True, timeout=180)
        files, pages = build_site(directory)
        if args.epub:
            with ZipFile(args.epub) as archive:
                preview_dir = Path(temp) / "epub"
                archive.extractall(preview_dir)
            preview_files, preview_pages = build_site(preview_dir / "EPUB", preview=True, alternate=pages)
            if pages.keys() != preview_pages.keys():
                parser.error("EPUB and AZW3 must contain the same PDF reading pages")
            files, _ = build_site(directory, alternate=preview_pages)
            files.update(preview_files)
        files[DOWNLOAD_PATH] = (DOWNLOAD_TYPE, args.azw3.resolve())
        address = f"{args.bind}:{args.port}"
        handler = partial(ReaderHandler, files=files, network=args.lan, allowed_host=address)
        with ThreadingHTTPServer((str(args.bind), args.port), handler) as server:
            print(f"BookForge reader: http://{address}/ ({len(pages)} pages)", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
