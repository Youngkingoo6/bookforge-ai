"""Read-only review images and navigation use the project's selected PDF pages."""

from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import pymupdf as pdf

from bookforge.convert import prepare, revise
from bookforge.layout_settings import LAYOUT

if find_spec("celery") and find_spec("fastapi"):
    from workbench import api
else:
    api = None


@unittest.skipIf(api is None, "Workbench dependencies required")
class ReviewNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        original = root / "original.pdf"
        with pdf.open() as doc:
            for text in ("Outside selection", "Included page"):
                doc.new_page(width=360, height=480).insert_text((30, 45), text)
            doc.save(original)
        self.identifier = uuid4()
        selected = [[2, 2]]
        directory = root / "job"
        book = prepare(original, directory, rights="Original test fixture", page_ranges=selected)
        self.job = SimpleNamespace(directory=directory, revision=book.revision, page_ranges=selected)
        self.enterContext(patch.object(api, "Session"))
        self.enterContext(patch.object(api, "_job", return_value=self.job))
        self.enterContext(patch.object(api, "read_layout_settings", return_value=LAYOUT))
        self.addCleanup(api._preview_revision.cache_clear)

    def test_thumbnail_and_zoom_resolutions(self):
        thumb = api.page_thumbnail(self.identifier, 2)
        self.assertEqual(thumb.media_type, "image/jpeg")
        self.assertIn("private", thumb.headers["Cache-Control"])
        pixels = pdf.Pixmap(thumb.body)
        self.assertLessEqual(pixels.width, 192)
        self.assertLessEqual(pixels.height, 260)
        normal = pdf.Pixmap(api.page_picture(self.identifier, 2).body)
        detail = pdf.Pixmap(api.page_picture(self.identifier, 2, "detail").body)
        self.assertGreater(detail.width, normal.width)
        self.assertLessEqual(detail.height, 3200)
        self.assertEqual(detail.width * normal.height, normal.width * detail.height)

    def test_thumbnail_requires_selected_page_and_intact_revision(self):
        def rejected(number, code):
            with self.assertRaises(api.HTTPException) as raised:
                api.page_thumbnail(self.identifier, number)
            self.assertEqual(raised.exception.status_code, code)

        rejected(1, 404)
        self.job.page_ranges = None
        rejected(1, 404)
        rejected(3, 404)
        api.page_thumbnail(self.identifier, 2)
        original = self.job.directory / "source.pdf"
        original.write_bytes(original.read_bytes() + b"changed")
        rejected(2, 409)
        self.job.revision = None
        rejected(2, 409)

    def test_filters_follow_current_revision(self):
        page, = api.book_info(self.identifier)["pages"]
        self.assertEqual(page["number"], 2)
        self.assertFalse(page["corrected"] or page["has_image"] or page["omitted"])
        book = revise(self.job.directory, self.job.revision, 2, use_source_image=True, manual=True)
        self.job.revision = book.revision
        page, = api.book_info(self.identifier)["pages"]
        self.assertTrue(page["corrected"] and page["fallback"] and page["has_image"])
        self.assertFalse(page["needs_review"])

    def test_continuous_preview_reuses_only_intact_files(self):
        with patch.object(api, "read_revision", wraps=api.read_revision) as read:
            api.book_info(self.identifier)
            api.page_picture(self.identifier, 2)
            api.epub_source(self.identifier, 2)
            api.page_info(self.identifier, 2)
            self.assertEqual(read.call_count, 1)
            # Other callers, including downloads, still do a fresh validation.
            api._current_book(self.job)
            self.assertEqual(read.call_count, 2)
        path = self.job.directory / "revisions" / self.job.revision / "bookir.json"
        path.write_text("{}")
        with self.assertRaises(api.HTTPException) as raised:
            api.page_info(self.identifier, 2)
        self.assertEqual(raised.exception.status_code, 409)

    def test_preview_revalidates_modified_assets(self):
        book = revise(self.job.directory, self.job.revision, 2, use_source_image=True, manual=True)
        self.job.revision = book.revision
        api.epub_source(self.identifier, 2)
        asset = next((self.job.directory / "revisions" / book.revision / "assets").iterdir())
        asset.write_bytes(b"changed")
        with self.assertRaises(api.HTTPException) as raised:
            api.epub_source(self.identifier, 2)
        self.assertEqual(raised.exception.status_code, 409)
