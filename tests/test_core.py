"""Acceptance checks against authored source text and the phase-one benchmark."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf

from bookforge.convert import export, prepare, read_revision, revise
from bookforge.extract import digest_file
from bookforge.ir import Book

ROOT = Path(__file__).resolve().parents[1]
JAR = ROOT / ".tools/epubcheck-5.4.0/epubcheck.jar"
BENCHMARK = ROOT / "output/pdf/benchmark.pdf"
EXPECTED = ["A chapter with a title across the columns", "Left first.", "Left second.",
            "Right first.", "Right second."]


def fixture(path):
    with pdf.open() as doc:
        page = doc.new_page(width=440, height=400)
        positions = [(30, 40), (30, 95), (30, 120), (245, 95), (245, 120)]
        # Intentionally use PDF drawing order that differs from two-column reading order.
        for i in (3, 1, 4, 2, 0):
            page.insert_text(positions[i], EXPECTED[i], fontsize=19 if i == 0 else 11)
        page = doc.new_page(width=440, height=400)
        page.insert_text((40, 50), "A rotated page.")
        page.set_rotation(90)
        doc.set_toc([[1, EXPECTED[0], 1], [2, "A rotated page.", 2]])
        doc.save(path)


class CoreAcceptance(unittest.TestCase):
    def test_reading_order_sources_and_review_history(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture")
            self.assertEqual([item.text for item in book.pages[0].blocks], EXPECTED)
            self.assertTrue(all(len(item.sources) == 1 for item in book.pages[0].blocks))
            self.assertEqual(book.pages[1].blocks[0].reason, "page_has_rotation_annotations_or_widgets")
            self.assertEqual([item.target for item in book.outline], ["p1-1", "p2-1"])
            self.assertEqual(book, Book.model_validate_json(book.model_dump_json()))
            self.assertEqual(book, prepare(source, work, rights="Original test fixture"))
            ids = [item.id for item in reversed(book.pages[0].blocks)]
            review = revise(work, book.revision, 1, order=ids)
            self.assertEqual(review.parent_revision, book.revision)
            self.assertEqual([item.text for item in review.pages[0].blocks], list(reversed(EXPECTED)))
            self.assertEqual(read_revision(work, book.revision)[0], book)
            self.assertEqual(revise(work, book.revision, 1, order=ids), review)
            image_revision = revise(work, review.revision, 1, use_source_image=True)
            self.assertEqual(image_revision.outline[0].target, image_revision.pages[0].blocks[0].id)
            self.assertEqual(image_revision.pages[0].blocks[0].reason, "review_source_image")
            with self.assertRaises(ValueError):
                revise(work, book.revision, 1, order=ids[:-1])

    def test_deterministic_publish_asset_repair_and_checker_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture")
            corrupt_jar = root / "invalid.jar"
            corrupt_jar.write_text("Not a JAR")
            with self.assertRaises(subprocess.CalledProcessError):
                export(work, book.revision, corrupt_jar)
            self.assertEqual(list((work / "exports").iterdir()), [])
            self.assertEqual(len(list((work / "failures").glob("*-epubcheck.txt"))), 1)
            published = export(work, book.revision, JAR, kindle=True)
            self.assertTrue((published / "book.azw3").stat().st_size > 0)
            self.assertIn("No errors or warnings", (published / "epubcheck.txt").read_text())
            digest = digest_file(published / "book.epub")
            (published / "book.epub").write_bytes(b"incomplete")
            self.assertEqual(export(work, book.revision, JAR, kindle=True), published)
            self.assertEqual(digest_file(published / "book.epub"), digest)
            _, assets = read_revision(work, book.revision)
            (assets / book.pages[1].blocks[0].asset.filename).unlink()
            self.assertEqual(prepare(source, work, rights="Original test fixture"), book)
            self.assertEqual(export(work, book.revision, JAR, kindle=True), published)

    def test_copy_restricted_pdf_is_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "restricted.pdf"
            with pdf.open() as doc:
                doc.new_page().insert_text((20, 30), "Protected fixture.")
                doc.save(target, encryption=pdf.PDF_ENCRYPT_AES_256, owner_pw="owner-example",
                         user_pw="", permissions=pdf.PDF_PERM_PRINT)
            with self.assertRaisesRegex(ValueError, "copy-restricted"):
                prepare(target, root / "job", rights="Fixture")
            self.assertFalse((root / "job/source.pdf").exists())

    def test_benchmark_roundtrip_and_native_representations(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            model = ROOT / ".cache/mineru-result.zip"
            self.assertTrue(model.is_file(), "Run scripts/run_model_cpu.sh mineru to prepare the benchmark sidecar")
            book = prepare(BENCHMARK, work, rights="OpenStax CC BY 4.0, attribution on source pages",
                           adapters=[("mineru", model)])
            self.assertEqual(len(book.pages), 26)
            self.assertEqual(len(book.outline), 9)
            self.assertEqual(book.outline[0].title, "Chapter\u00a01.\u00a0Units and Measurement")
            worksheet = book.pages[24].blocks
            self.assertEqual([block.text for block in worksheet if block.text], [
                "Controlled mechanics worksheet", "Measure the distance before estimating velocity.",
                "Record the time after measuring the distance.", "速度等于位移除以时间。",
            ])
            self.assertTrue(any(b.kind == "vector" and b.asset.method == "vector" for b in worksheet))
            self.assertTrue(any(b.kind == "image" and b.asset.method == "original" for b in worksheet))
            self.assertTrue(any(b.kind == "formula" and b.asset.method == "render" for b in worksheet))
            self.assertIn([["Trial", "Distance", "Time"], ["A", "12 m", "3 s"], ["B", "15 m", "5 s"]],
                          [b.cells for b in worksheet])
            self.assertTrue(any(b.kind == "table" and b.asset and b.reason for b in worksheet))
            self.assertEqual(book.pages[25].blocks[0].reason, "page_has_no_native_text")
            with pdf.open(BENCHMARK) as original:
                for src_page, parsed in zip(original, book.pages, strict=True):
                    regions = [pdf.Rect(source.bbox) for block in parsed.blocks for source in block.sources]
                    for x0, y0, x1, y1, word, *_ in src_page.get_text("words"):
                        midpoint = pdf.Point((x0 + x1) / 2, (y0 + y1) / 2)
                        self.assertTrue(any(region.contains(midpoint) for region in regions),
                                        f"Uncovered native word {word!r} on page {parsed.number}")
            published = export(work, book.revision, JAR, kindle=True)
            manifest = json.loads((published / "manifest.json").read_text())
            self.assertEqual(manifest["revision"], book.revision)
            with ZipFile(published / "book.epub") as archive:
                self.assertIsNone(archive.testzip())
                root = ET.fromstring(archive.read("EPUB/nav.xhtml"))
                self.assertEqual(len(root.findall(".//{*}nav[@id='page-list']//{*}a")), 26)

    def test_other_parser_regions_are_source_bound(self):
        from bookforge.adapters import import_proposals
        marker = {"children": [{"bbox": [0, 0, 800, 400], "children": [
            {"block_type": "Equation", "bbox": [100, 50, 400, 300], "html": "candidate"}]}]}
        paddle = {"page_index": 0, "width": 800, "height": 400, "parsing_res_list": [
            {"block_label": "formula", "block_bbox": [100, 50, 400, 300], "block_content": "candidate"}]}
        for engine, data in (("marker", marker), ("paddleocr", paddle)):
            item = import_proposals(engine, data, [(400, 200)])[1][0]
            self.assertEqual(item.kind, "formula")
            self.assertEqual(item.source.bbox, (50.0, 25.0, 200.0, 150.0))


if __name__ == "__main__":
    unittest.main()
