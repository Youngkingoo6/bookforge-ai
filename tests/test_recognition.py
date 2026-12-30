"""Review diagnostics preserve model text, source coordinates and revision provenance."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from bookforge.adapters import import_proposals
from workbench.recognition import raw_recognition, recognition_issues


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job = SimpleNamespace(directory=Path(temp.name), parser="ocr", payload={"scan_mode": "advanced"},
                                   has_sidecar=False)
        self.book = SimpleNamespace(revision="review", source_sha256="input")
        self.page = SimpleNamespace(number=2, width=200, height=300)

    def test_original_is_bound_to_page_and_revision(self):
        data = {"metadata": {"producer": {"version": "4"}, "bookforge": {"source_sha256": "input"}},
                "pages": [{"page_idx": 0, "blocks": []},
                          {"page_idx": 1, "blocks": [{"type": "header", "content": "[No text]",
                                                      "bbox": [0.1, 0.2, 0.5, 0.6]},
                                                     {"type": "image", "bbox": [0.1, 0.7, 0.5, 0.8]}]}]}
        path = self.job.directory / "advanced-ocr.json"
        path.write_text(json.dumps(data))
        self.page.proposals = import_proposals("mineru", data, [(200, 300)] * 2, include_captions=True)[2]
        self.assertEqual(raw_recognition(self.job, self.book, self.page)["raw"], data["pages"][1])
        self.assertEqual([issue["index"] for issue in recognition_issues(self.page)], [0])
        self.book.source_sha256 = "different"
        self.assertIsNone(raw_recognition(self.job, self.book, self.page)["raw"])
        self.book.source_sha256 = "input"
        data["pages"][1]["blocks"][0]["content"] = "new scan"
        path.write_text(json.dumps(data))
        self.assertIsNone(raw_recognition(self.job, self.book, self.page)["raw"])
        path.unlink()
        self.assertIsNone(raw_recognition(self.job, self.book, self.page)["raw"])

    def test_original_import_formats_use_physical_page(self):
        marker = {"version": "2", "children": [
            {"bbox": [0, 0, 200, 300], "children": [{"block_type": "Text", "html": text,
                                                    "bbox": [1, 2, 3, 4]}]} for text in ("first", "<b>second</b>")]}
        paddle = [{"width": 200, "height": 300, "parsing_res_list": [
            {"block_label": "text", "block_content": text, "block_bbox": [1, 2, 3, 4]}]}
                  for text in ("first", "second")]
        self.job.has_sidecar = True
        for engine, data, item in [("marker", marker, marker["children"][1]), ("paddleocr", paddle, paddle[1])]:
            self.job.parser = engine
            (self.job.directory / "parser.json").write_text(json.dumps(data))
            self.page.proposals = import_proposals(engine, data, [(200, 300)] * 2)[2]
            self.assertEqual(raw_recognition(self.job, self.book, self.page)["raw"], item)
            self.assertEqual(list(recognition_issues(self.page)), [])
