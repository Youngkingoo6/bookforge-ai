"""Publish the acceptance benchmark through the deployed workbench and retain its USB sample."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urldefrag
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from check_workbench import call, create, post, wait_status


def normalized_text(root):
    return " ".join("".join(root.itertext()).split())


def validate_book(epub):
    with ZipFile(epub) as archive:
        root = ET.fromstring(archive.read("EPUB/nav.xhtml"))
        toc = root.findall(".//{*}nav[@id='toc']//{*}a")
        assert len(toc) == 9
        assert any("Chapter\u00a02.\u00a0Vectors" == item.text for item in toc)
        assert len(root.findall(".//{*}nav[@id='page-list']//{*}a")) == 26
        worksheet = ET.fromstring(archive.read("EPUB/p25.xhtml"))
        ground_truth = json.loads(Path("output/ground-truth.json").read_text())
        expected = ground_truth["worksheet"]
        assert all(region["expected"] in normalized_text(worksheet)
                   for region in expected if region["kind"] in {"section", "text"})
        expected_tables = sum(region["kind"] == "table" for region in expected)
        tables = worksheet.findall(".//{*}img[@class='table']")
        assert len(tables) == expected_tables
        assert all(archive.getinfo("EPUB/" + table.attrib["src"]).file_size > 0 for table in tables)
        assert {element.attrib["class"] for element in worksheet.findall(".//{*}img")} >= {
            "image", "vector", "table", "formula",
        }
        scanned = ET.fromstring(archive.read("EPUB/p26.xhtml"))
        assert scanned.find(".//{*}img[@class='page']") is not None
        return [(" ".join(item.text.split()), urldefrag(item.attrib["href"])[1]) for item in toc]


def validate_readback(epub, outline):
    with ZipFile(epub) as archive:
        assert archive.testzip() is None
        toc = ET.fromstring(archive.read("toc.ncx"))
        points = toc.findall(".//{*}navPoint")
        assert len(points) == len(outline)
        for point, (title, source_anchor) in zip(points, outline, strict=True):
            assert " ".join(point.findtext("{*}navLabel/{*}text").split()) == title
            path, fragment = urldefrag(point.find("{*}content").attrib["src"])
            destination = ET.fromstring(archive.read(path))
            assert destination.find(f".//*[@id='{source_anchor}']") is not None
            assert not fragment or destination.find(f".//*[@id='{fragment}']") is not None
            if title == "Controlled mechanics worksheet":
                assert "速度等于位移除以时间。" in normalized_text(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:18088")
    parser.add_argument("--out", type=Path, default=Path("output/workbench-release"))
    parser.add_argument("--mode", choices=["advanced", "basic"], default="advanced")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    base = args.base
    health = json.loads(call(base, "/health"))
    readiness = "mineru_advanced_local" if args.mode == "advanced" else "mineru_local"
    assert health["status"] == "ok" and health[readiness], health
    started = time.monotonic()
    job = create(base, Path("output/pdf/benchmark.pdf"), "OpenStax CC BY 4.0, attribution retained",
                 "BookForge Workbench Acceptance", parser="mineru", mode=args.mode)["id"]
    state = wait_status(base, job, "review", timeout=480)
    parsed_seconds = round(time.monotonic() - started, 2)
    assert state["pages"] == 26 and state["scan_mode"] == args.mode
    post(base, job, "export", {"revision": state["revision"], "kindle": True})
    ready = wait_status(base, job, "ready", timeout=180)
    names = {"book.epub": "BookForge-Workbench-Acceptance.epub",
             "book.azw3": "BookForge-Workbench-Acceptance.azw3",
             "epubcheck.txt": "epubcheck.txt", "quality.json": "quality.json"}
    products = {}
    for key, filename in names.items():
        blob = call(base, f"/jobs/{job}/download/{key}")
        (args.out / filename).write_bytes(blob)
        products[filename] = {"sha256": sha256(blob).hexdigest(), "bytes": len(blob)}
    outline = validate_book(args.out / names["book.epub"])
    assert b"No errors or warnings" in (args.out / "epubcheck.txt").read_bytes()
    with TemporaryDirectory() as directory:
        result = Path(directory) / "readback.epub"
        subprocess.run(["ebook-convert", str(args.out / names["book.azw3"]), str(result)],
                       check=True, capture_output=True)
        validate_readback(result, outline)
    receipt = {"job": job, "revision": ready["revision"], "automatic_mineru_seconds": parsed_seconds,
               "source_pages": ready["pages"], "epubcheck": "zero errors and warnings",
               "azw3_roundtrip": "passed", "files": products}
    (args.out / "release-check.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
