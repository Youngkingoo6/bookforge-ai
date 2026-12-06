"""Acceptance checks against authored source text and the phase-one benchmark."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pymupdf as pdf

from bookforge.convert import _apply_page_source, _refine_page, export, prepare, read_revision, refine_book, restore_reviewed_layout, revise, undo_change
from bookforge.epub import _render_page, epub_style, page_xhtml, write_epub
from bookforge.review import active_page_changes, describe_change, latest_manual_changes, review_chain
from bookforge.extract import _scan_blocks, digest_file, scan_text
from bookforge.ir import Asset, Block, Book, Page, Proposal, SourceRef
from bookforge.layout_settings import LAYOUT
from bookforge.notes import classify_margin_notes, note_groups
from bookforge.scan_layout import page_structure, survey_panel_crops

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
    def test_selected_page_preserves_pdf_number_in_review_and_epub(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture", page_ranges=[[2, 2]])
            self.assertEqual(digest_file(work / "source.pdf"), digest_file(source))
            self.assertEqual(book.pdf_page_count, 2)
            self.assertEqual([page.number for page in book.pages], [2])
            self.assertIsNone(book.page_by_number(1))
            self.assertEqual([item.source.page for item in book.outline], [2])
            self.assertTrue(all(block.sources[0].page == 2 for block in book.pages[0].blocks))
            with self.assertRaisesRegex(ValueError, "不在项目的转换范围"):
                revise(work, book.revision, 1, use_source_image=True)
            result = export(work, book.revision, JAR)
            with ZipFile(result / "book.epub") as archive:
                self.assertNotIn("EPUB/p1.xhtml", archive.namelist())
                self.assertIn("EPUB/p2.xhtml", archive.namelist())
                self.assertIn(b'p2.xhtml#page-2', archive.read("EPUB/nav.xhtml"))

    def test_export_metadata_and_independent_padding(self):
        # An existing single padding setting supplies the vertical value on upgrade.
        layout = type(LAYOUT).model_validate({"page_padding": .12})
        self.assertIn("padding: 12% 2%", epub_style(layout))
        self.assertIn("padding: 5% 2%", epub_style(LAYOUT))
        layout = layout.model_copy(update={"page_padding_horizontal": .03})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root / "input.pdf")
            work = root / "job"
            book = prepare(root / "input.pdf", work, rights="Original test fixture")
            first = export(work, book.revision, JAR, layout=layout)
            named = export(work, book.revision, JAR, layout=layout, author="A & B")
            self.assertNotEqual(first, named)
            with ZipFile(named / "book.epub") as archive:
                self.assertIn(b"padding: 12% 3%", archive.read("EPUB/book.css"))
                opf = ET.fromstring(archive.read("EPUB/package.opf"))
                self.assertEqual(opf.findtext(".//{*}creator"), "A & B")
            self.assertEqual(named, export(work, book.revision, JAR, layout=layout, author=" A & B "))

    def test_only_confirmed_cover_is_registered(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            with pdf.open(source) as document:
                document[0].set_rotation(90)
                document.save(root / "rotated.pdf")
            book = prepare(root / "rotated.pdf", work, rights="Original test fixture")
            book, assets = read_revision(work, book.revision)
            block = book.pages[0].blocks[0]
            for reason in ("page_has_rotation_annotations_or_widgets", "illustrated_cover_preserved"):
                block.reason = reason
                write_epub(book, assets, root / "out.epub")
                with ZipFile(root / "out.epub") as archive:
                    opf = ET.fromstring(archive.read("EPUB/package.opf"))
                    cover = opf.find(".//*[@properties='cover-image']")
                    meta = opf.find(".//{*}meta[@name='cover']")
                    if reason == "illustrated_cover_preserved":
                        self.assertEqual(cover.get("href"), "assets/" + block.asset.filename)
                        self.assertEqual(meta.get("content"), cover.get("id"))
                    else:
                        self.assertIsNone(cover)
                        self.assertIsNone(meta)

    def test_sparse_original_page_numbers_survive_review_undo_and_legacy_compaction(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            with pdf.open() as document:
                for number in range(1, 7):
                    page = document.new_page(width=440, height=400)
                    page.insert_text((30, 40), f"Original page {number}")
                document.set_toc([[1, f"Original page {number}", number] for number in range(1, 7)])
                document.save(source)

            selected = [1, 3, 5]
            book = prepare(source, work, rights="Original test fixture", page_ranges=[[n, n] for n in selected])
            self.assertEqual([page.number for page in book.pages], selected)
            self.assertEqual([entry.source.page for entry in book.outline], selected)
            self.assertEqual(book.pdf_page_count, 6)

            path = work / "revisions" / book.revision / "bookir.json"
            legacy = json.loads(path.read_bytes())
            legacy.pop("source_page_count")
            for number in (2, 4, 6):
                legacy["pages"].append({"number": number, "width": 440, "height": 400, "rotation": 0,
                                        "blocks": [], "excluded": True, "omissions": [{"reason": "outside_page_range",
                                            "source": {"page": number, "bbox": [0, 0, 440, 400]}}]})
            legacy["pages"].sort(key=lambda page: page["number"])
            path.write_text(json.dumps(legacy), encoding="utf-8")
            compact = refine_book(work, book.revision, {}, recover_regions=False)
            self.assertNotEqual(compact.revision, book.revision)
            stored, _ = read_revision(work, compact.revision)
            self.assertEqual([page.number for page in stored.pages], selected)
            self.assertEqual(stored.pdf_page_count, 6)
            self.assertEqual(json.loads(path.read_bytes()), legacy)

            edited = revise(work, stored.revision, 5, text_edit={"block": "p5-1", "text": "Corrected"}, manual=True)
            self.assertEqual(edited.page_by_number(5).blocks[0].text, "Corrected")
            self.assertEqual(edited.page_by_number(3).blocks[0].text, "Original page 3")
            undone = undo_change(work, edited.revision, 5, edited.revision)
            self.assertEqual(undone.page_by_number(5), stored.page_by_number(5))
            self.assertEqual([page.number for page in undone.pages], selected)

    def test_rescan_keeps_reviewed_geometry_and_undo_uses_new_unreviewed_page(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with pdf.open() as document:
                for _ in range(2):
                    document.new_page(width=440, height=400)
                document.set_toc([[1, "First", 1], [1, "Second", 2]])
                document.save(root / "input.pdf")
            work = root / "book"
            adapter = root / "scan.json"

            def recognize(texts, bbox):
                adapter.write_text(json.dumps({"metadata": {"producer": {"version": "fixture"}}, "pages": [
                    {"page_idx": i, "blocks": [{"type": "text", "bbox": bbox, "content": text}]}
                    for i, text in enumerate(texts)]}))
                return prepare(root / "input.pdf", work, rights="fixture", prefer_ocr=True, adapters=[("mineru", adapter)])

            base = recognize(["First", "Second"], [.1, .1, .5, .2])
            first = base.pages[0]
            edit = {"block": first.blocks[0].id, "text": "Reviewed chapter"}
            prior = revise(work, base.revision, 1, text_edit=edit, manual=True)
            cancelled = revise(work, prior.revision, 2, use_source_image=True, manual=True)
            previous = undo_change(work, cancelled.revision, 2, cancelled.revision)

            # A new recognizer reuses both IDs for text at different source positions.
            scan = recognize(["New segmentation.", "New second page."], [.2, .3, .85, .45])
            self.assertNotEqual(scan.pages[0].blocks[0].sources, first.blocks[0].sources)
            self.assertEqual(scan.pages[0].blocks[0].id, edit["block"])
            self.assertEqual(scan.pages[1].blocks[0].text, "New second page.")
            result = restore_reviewed_layout(work, previous.revision, scan)
            self.assertEqual(result.pages, [prior.pages[0], scan.pages[1]])
            self.assertEqual(result.outline[1].target, "page-2")
            self.assertEqual(restore_reviewed_layout(work, result.revision, scan).revision, result.revision)
            self.assertEqual(restore_reviewed_layout(work, previous.revision, scan).revision, result.revision)
            self.assertEqual([r["id"] for r in latest_manual_changes(review_chain(work, result.revision))],
                             [prior.revision])

            edited = revise(work, result.revision, 2, excluded=True, manual=True)
            undo = undo_change(work, edited.revision, 2, edited.revision)
            self.assertEqual(undo.pages[1], scan.pages[1])
            undo = undo_change(work, undo.revision, 1, prior.revision)
            self.assertEqual(undo.pages, [first, scan.pages[1]])
            self.assertEqual(restore_reviewed_layout(work, base.revision, scan).revision, scan.revision)

    def test_rescan_restores_batch_outline_crops_and_checks_page_range(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root / "input.pdf")
            base = prepare(root / "input.pdf", root, rights="fixture")
            approved = refine_book(root, base.revision,
                                   {1: {"source_crops": [{"bbox": [35, 70, 165, 105], "label": "Original region"}]}},
                                   outline=[{"level": 1, "title": "Reviewed", "target": "page-1"}],
                                   recover_regions=False)
            restored = restore_reviewed_layout(root, approved.revision, base)
            self.assertEqual(restored.revision, approved.revision)
            self.assertEqual(restored.outline, approved.outline)
            scan = prepare(root / "input.pdf", root, rights="fixture", page_ranges=[[2, 2]])
            with self.assertRaisesRegex(ValueError, "范围"):
                restore_reviewed_layout(root, approved.revision, scan)

    def test_survey_crop_keeps_graph_and_credit_while_excluding_adjacent_prose(self):
        def text_block(index, box, text):
            return Block(id=f"p1-{index}", kind="text", text=text,
                         sources=[SourceRef(page=1, bbox=box)])

        def image_block(index, box):
            source = SourceRef(page=1, bbox=box)
            return Block(id=f"p1-{index}", kind="image", sources=[source],
                         asset=Asset(sha256="0" * 64, media_type="image/png", source=source, method="render"))

        page = Page(number=1, width=480, height=700, rotation=0, blocks=[
            text_block(1, (40, 96, 235, 244), "The model assumes that"),
            image_block(2, (243, 92, 431, 116)),
            text_block(3, (249, 120, 420, 144), "What experts think about this market"),
            image_block(4, (290, 148, 360, 199)),
            text_block(5, (249, 203, 420, 214), "Unfamiliar credit or OCR typo"),
            text_block(6, (40, 246, 350, 268), "participants respond to incentives."),
            text_block(7, (40, 270, 350, 290), "Here is the next paragraph."),
        ])
        crops = survey_panel_crops(page)
        self.assertEqual(crops[0]["cover"], ["p1-3", "p1-4", "p1-5"])
        mirrored = page.model_copy(deep=True)
        for block in mirrored.blocks:
            source = block.sources[0]
            left, top, right, bottom = source.bbox
            frame = source.model_copy(update={"bbox": (page.width - right, top, page.width - left, bottom)})
            block.sources = [frame]
            if block.asset:
                block.asset.source = frame
        self.assertEqual(survey_panel_crops(mirrored)[0]["cover"], crops[0]["cover"])
        page.blocks.insert(2, text_block(8, (220, 147, 310, 174), "Unrelated overlapping text"))
        self.assertEqual(survey_panel_crops(page), [])

    def test_tall_survey_gets_its_own_row_without_resizing_other_illustrations(self):
        for role, height, mode, dedicated in [
                ("survey-panel", 400, "responsive", True), ("survey-panel", 400, "reading_width", True), ("survey-panel", 400, "columns", False),
                ("survey-panel", 140, "reading_width", False), (None, 400, "reading_width", False)]:
            with self.subTest(role=role, height=height, mode=mode):
                source = SourceRef(page=1, bbox=(240, 60, 435, 60 + height))
                image = Block(id="p1-2", kind="image", sources=[source], reason="verified_source_region",
                              label="专家看法", layout=role,
                              asset=Asset(sha256="0" * 64, media_type="image/png",
                                                      source=source, method="render"))
                text = Block(id="p1-1", kind="text", text="Adjacent prose with a line",
                             sources=[SourceRef(page=1, bbox=(40, 60, 230, 450))])
                continuation = Block(id="p1-3", kind="text", text="continuing below the panel.",
                                     sources=[SourceRef(page=1, bbox=(40, 461, 400, 472))])
                page = Page(number=1, width=475, height=700, rotation=0, blocks=[text, image, continuation])
                book = Book(revision="0"*64, source_sha256="1"*64, title="Survey", language="en",
                            rights="test", pages=[page])
                root = ET.fromstring(page_xhtml(book, page, layout=LAYOUT.model_copy(update={"tall_survey_panels": mode})))
                panel = root.find(".//*[@class='page-band survey-panel-row']")
                self.assertEqual(panel is not None, dedicated)
                pair = root.find(".//*[@class='survey-pair']")
                self.assertEqual(pair is not None, mode == "responsive")
                if pair is not None:
                    self.assertEqual([band.find(".//*[@id]").get("id") for band in pair],
                                     [text.id, continuation.id, image.id])
                    self.assertIn("grid-template-columns:minmax(0,190.000fr) minmax(0,195.000fr)", pair.get("style"))
                if dedicated:
                    self.assertEqual([e.get("id") for e in panel.iter() if e.get("id")], [image.id])
                    self.assertEqual([e.get("id") for e in root.iter() if (e.get("id") or "").startswith("p1-")],
                                     [text.id, continuation.id, image.id])
                self.assertEqual(len(root.findall(".//*[@id='p1-2']")), 1)

    def test_unreadable_ocr_uses_source_pixels_and_omits_only_solid_regions(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            assets = Path(tmp)
            page = document.new_page(width=200, height=220)
            rows = [("header", "[No text]"), ("text", "no TEXT"), ("text", ""),
                    ("footnote", "line 1\n[NO TEXT]"), ("text", "uncertain"),
                    ("text", "There is no text here."), ("text", "[NO TEXT]")]
            proposals = []
            for i, (kind, text) in enumerate(rows):
                y = 10 + i * 25
                box = (10, y, 160, y + 20)
                if i == 6:
                    page.draw_rect(box, color=None, fill=(.1, .3, .6))
                else:
                    # Extremely pale strokes still count as content.
                    page.draw_line((11, y+8), (55, y+8), color=(.99, .99, .99))
                proposals.append(Proposal(engine="mineru", version="test", kind=kind, text=text,
                                          confidence=.2 if i == 4 else None, source=SourceRef(page=1, bbox=box)))
            omissions = []
            blocks = _scan_blocks(page, assets, proposals, omissions)
            self.assertEqual([b.kind for b in blocks], ["image"] * 5 + ["text"])
            self.assertEqual(blocks[3].annotation, "footnote")
            self.assertEqual(blocks[5].text, rows[5][1])
            for block, proposal in zip(blocks[:5], proposals[:5], strict=True):
                rect = pdf.Rect(block.asset.source.bbox)
                self.assertTrue(rect.contains(pdf.Rect(proposal.source.bbox)))
                self.assertEqual((assets / block.asset.filename).read_bytes(),
                                 page.get_pixmap(clip=rect, dpi=block.asset.dpi).tobytes("png"))
            self.assertEqual(omissions, [{"source": proposals[-1].source, "reason": "decorative_color_block"}])
            keep = LAYOUT.model_copy(update={"unreadable_region": "keep_all"})
            self.assertNotEqual(keep.extraction_values(), LAYOUT.extraction_values())
            self.assertEqual(_scan_blocks(page, assets, proposals, [], layout=keep)[-1].kind, "image")

            # Removing a plain background must not swallow a partly overlapping transcription.
            graphic = proposals[-1].model_copy(update={"kind": "image"})
            label = Proposal(engine="mineru", version="test", kind="text", text="Label",
                             source=SourceRef(page=1, bbox=(10, 158, 160, 180)))
            page.draw_line((12, 159), (45, 159))
            self.assertEqual([b.text for b in _scan_blocks(page, assets, [graphic, label], [])], ["Label"])

            # An old OCR placeholder also recovers during refinement, leaving a human correction intact.
            old = [Block(id=f"p1-{i}", kind="text", text="[NO TEXT]", sources=[proposals[n].source], reason=reason)
                   for i, (n, reason) in enumerate([(0, "ocr_transcription_review"), (1, "review_text_correction"),
                                                     (6, "ocr_transcription_review")], 1)]
            ir = Page(number=1, width=200, height=220, rotation=0, blocks=old, proposals=proposals)
            book = Book(title="OCR", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[ir])
            _refine_page(book, ir, page, assets, {}, True, LAYOUT)
            self.assertEqual([(b.id, b.kind) for b in ir.blocks], [("p1-1", "image"), ("p1-2", "text")])
            self.assertEqual(ir.blocks[0].asset, blocks[0].asset)
            self.assertEqual(ir.omissions[0].source, proposals[-1].source)

    def test_ocr_failure_description_preserves_the_margin_art(self):
        report = ("The image contains no discernible text or characters. It is a graphical representation "
                  "of a stylized figure. Therefore, no OCR output can be generated from this image.")
        with TemporaryDirectory() as tmp, pdf.open() as document:
            page = document.new_page(width=220, height=300)
            source = SourceRef(page=1, bbox=(12, 40, 32, 120))
            side = Proposal(engine="mineru", version="test", kind="aside_text", text=report, source=source)
            body = Proposal(engine="mineru", version="test", kind="text",
                            text="The image contains no text.",
                            source=SourceRef(page=1, bbox=(60, 40, 200, 200)))
            for y in (55, 108):
                page.draw_line((13, y), (31, y), width=1.5)
            image, text = _scan_blocks(page, Path(tmp), [side, body], [])
            self.assertEqual(image.kind, "image")
            self.assertTrue(pdf.Rect(image.asset.source.bbox).contains(pdf.Rect(source.bbox)))
            self.assertEqual(text.text, body.text)
            ir = Page(number=1, width=220, height=300, rotation=0, blocks=[image, text], proposals=[side, body])
            book = Book(title="Margin art", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[ir])
            side.text = "OCR transcription is independent of the retained image dimensions"
            for reason in ("ocr_region_needs_review", "review_source_region"):
                image.reason = reason
                img = ET.fromstring(page_xhtml(book, ir)).find(".//{*}img")
                self.assertEqual(img.get("width"), "31")  # 23 PDF points including the crop margin.
            side.text = report
            blank = document.new_page(width=220, height=300)
            omissions = []
            self.assertEqual([b.text for b in _scan_blocks(blank, Path(tmp), [side, body], omissions)], [body.text])
            self.assertEqual(omissions[0]["reason"], "decorative_color_block")

    def test_solid_scan_leaves_no_image_and_unboxed_ink_keeps_full_page(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            assets = Path(tmp)
            original = document.new_page(width=100, height=120)
            original.draw_rect(original.rect, color=None, fill=(.8, .9, .8))
            box = (20, 30, 80, 50)
            original.draw_rect(box, color=None, fill=(.2, .4, .6))
            source = SourceRef(page=1, bbox=box)
            proposals = [Proposal(engine="mineru", version="test", source=source, kind="text", text="No text")]
            omissions = []
            blocks = _scan_blocks(original, assets, proposals, omissions)
            self.assertEqual(blocks, [])
            self.assertEqual([o["reason"] for o in omissions], ["decorative_color_block", "blank_scan"])
            page = Page(number=1, width=100, height=120, rotation=0, blocks=blocks, omissions=omissions)
            book = Book(title="Blank", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[page])
            self.assertNotIn("<img", page_xhtml(book, page))
            original.draw_line((25, 80), (60, 80))
            for candidates in (proposals, []):
                omissions = []
                block, = _scan_blocks(original, assets, candidates, omissions)
                self.assertEqual(block.kind, "page")
                self.assertEqual(block.asset.source.bbox, tuple(original.rect))
                self.assertEqual(omissions, [])

    def test_scan_restores_round_list_marks_without_changing_printed_dashes(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=420, height=550)
            for y, word in [(80, "Single item"), (120, "First item"), (136, "Second item")]:
                original.draw_circle((55, y - 3.5), 1.15, color=None, fill=(0, 0, 0))
                original.insert_text((66, y), word, fontsize=10)
            original.draw_line((52, 173), (58, 173), width=.8)
            original.insert_text((66, 176), "Literal dash and ISBN 978-7", fontsize=10)
            proposals = [
                Proposal(engine="mineru", version="test", kind=kind, text=text,
                         source=SourceRef(page=1, bbox=box))
                for kind, text, box in [
                    ("text", r"\- Single item", (52, 70, 150, 83)),
                    ("list", "- First item\n- Second item", (52, 110, 150, 139)),
                    ("text", "- Literal dash and ISBN 978-7", (51, 166, 230, 179)),
                ]
            ]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            self.assertEqual([block.text for block in blocks],
                             ["• Single item", "• First item\n• Second item", "- Literal dash and ISBN 978-7"])
            for proposal, text, expected in (
                (proposals[0], "·Single item", "•Single item"),
                (proposals[1], "· First item\n·Second item", "• First item\n•Second item"),
                (proposals[2], "· Literal dash", "· Literal dash"),
                (proposals[0], "A·B", "A·B"),
                (proposals[0], "· First\n· Second", "· First\n· Second"),
            ):
                self.assertEqual(scan_text(proposal.model_copy(update={"text": text}), 420, source_page=original),
                                 expected)

    def test_printed_fill_in_lines_remove_ocr_escapes_and_match_equal_widths(self):
        with pdf.open() as document:
            original = document.new_page(width=300, height=200)
            original.draw_line((50, 60), (78, 60), width=.6)
            original.draw_line((65, 82), (93, 82), width=.6)
            raw = r"a. 填入\_\_\_\_。" + "\n" + r"b.\_为答案。"
            proposal = Proposal(engine="mineru", version="test", kind="list", text=raw,
                                source=SourceRef(page=1, bbox=(25, 40, 140, 95)))
            self.assertEqual(scan_text(proposal, 300, source_page=original), "a. 填入____。\nb.____为答案。")
            literal = proposal.model_copy(update={"text": r"a. Vantage\_DS"})
            self.assertEqual(scan_text(literal, 300, source_page=original), literal.text)
            original.draw_line((93, 82), (112, 82), width=.6)
            self.assertEqual(scan_text(proposal, 300, source_page=original), "a. 填入____。\nb._为答案。")
            original.draw_line((55, 42), (83, 42), width=.6)
            self.assertEqual(scan_text(proposal, 300, source_page=original), raw)

    def test_simple_inline_math_keeps_prose_reflowable(self):
        value = Proposal(engine="mineru", version="test", kind="text",
                         source=SourceRef(page=1, bbox=(20, 110, 400, 130)),
                         text=r"若 $P \times Q$ 中 $P = 4$，$Q = 100$，曲线从 $S_{1}$ 移动到 $S _ { 2 }。$")
        self.assertEqual(scan_text(value, 440), "若 P × Q 中 P = 4，Q = 100，曲线从 S₁ 移动到 S₂。")
        parenthesized = value.model_copy(update={"text": r"总收益 $(P \times Q)$ 除以产量 $(Q)$ 。"})
        self.assertEqual(scan_text(parenthesized, 440), "总收益 (P × Q) 除以产量 (Q) 。")
        unresolved = value.model_copy(update={"text": r"复杂公式 $(P \times Q^{2})$。"})
        self.assertIsNone(scan_text(unresolved, 440))
        complex_formula = value.model_copy(update={"text": r"这段包含 $\frac{a}{b}$。"})
        self.assertIsNone(scan_text(complex_formula, 440))

    def test_scan_keeps_containing_figure_instead_of_nested_chart_and_caption(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=440, height=520)
            original.draw_line((125, 260), (360, 141))
            regions = [
                ("image", (32, 100, 410, 300), ""),
                ("chart", (110, 125, 382, 280), ""),
                ("captions", (42, 120, 99, 242), "Graph caption embedded in the frame."),
                ("captions", (130, 314, 300, 338), "Independent text outside the frame."),
            ]
            proposals = [Proposal(engine="mineru", version="test", kind=kind, text=value,
                                  source=SourceRef(page=1, bbox=bbox)) for kind, bbox, value in regions]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            self.assertEqual([block.kind for block in blocks], ["image", "text"])
            self.assertIn("outside", blocks[1].text)

    def test_scan_preserves_connected_list_from_source_before_transcribing(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=440, height=520)
            for y, name in [(118, "Chapter 5"), (139, "Chapter 6")]:
                original.insert_text((47, y), name, fontsize=12)
                original.draw_line((119, y - 3), (250, y - 3))
                original.insert_text((255, y), "A separate explanation", fontsize=12)
            original.insert_text((45, 215), "An ordinary list", fontsize=12)
            original.insert_text((45, 236), "A second list item", fontsize=12)
            regions = [
                ("text", (43, 126, 106, 142), "Chapter 6"),
                ("list", (40, 103, 393, 148), "Chapter 5 A separate explanation"),
                ("list", (40, 197, 393, 245), "An ordinary list\nA second list item"),
            ]
            proposals = [Proposal(engine="mineru", version="test", kind=kind, text=value,
                                  source=SourceRef(page=1, bbox=bbox)) for kind, bbox, value in regions]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            self.assertEqual([block.kind for block in blocks], ["image", "text"])
            self.assertEqual(blocks[0].reason, "ocr_connected_diagram_source_region")
            asset = blocks[0].asset
            rect = pdf.Rect(asset.source.bbox)
            self.assertTrue(rect.contains(pdf.Rect(regions[1][1])))
            original_crop = original.get_pixmap(clip=rect, dpi=asset.dpi).tobytes("png")
            self.assertEqual((Path(tmp) / asset.filename).read_bytes(), original_crop)
            self.assertEqual(blocks[1].text, regions[2][2])

    def test_scan_reassembles_split_connected_regions_between_headings(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=440, height=520)
            regions = []
            for top, title in [(72, "Reading guide"), (192, "Ordinary columns")]:
                original.insert_text((45, top), title, fontsize=15)
                original.insert_text((45, top + 31), "Topic one", fontsize=12)
                original.insert_text((45, top + 50), "Topic two", fontsize=12)
                original.insert_text((247, top + 40), "An explanation across both lines", fontsize=10)
                regions.extend([
                    ("paragraph_title", (45, top - 15, 188, top + 2), title),
                    ("text", (45, top + 17, 124, top + 33), "Topic one"),
                    ("text", (45, top + 36, 125, top + 52), "Topic two"),
                    ("text", (246, top + 26, 402, top + 43), "An explanation across both lines"),
                ])
            original.draw_line((156, 99), (221, 99))
            original.draw_line((156, 118), (221, 118))
            original.draw_line((221, 99), (221, 118))
            original.draw_line((221, 108), (239, 108))
            regions.insert(3, ("image", (153, 97, 242, 121), ""))
            proposals = [Proposal(engine="mineru", version="test", kind=kind, text=value,
                                  source=SourceRef(page=1, bbox=bbox)) for kind, bbox, value in regions]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            self.assertEqual([block.kind for block in blocks],
                             ["heading", "image", "heading", "text", "text", "text"])
            self.assertEqual(blocks[1].reason, "ocr_connected_diagram_source_region")
            crop = pdf.Rect(blocks[1].asset.source.bbox)
            self.assertTrue(all(crop.contains(pdf.Rect(box)) for _, box, _ in regions[1:5]))
            self.assertEqual(blocks[2].text, "Ordinary columns")

    def test_scan_recovers_unruled_directory_rows_from_a_table_proposal(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=440, height=520)
            table = (41, 79, 176, 132)
            regions = [
                ("table", table, "| Summary | 010 |\n| --- | --- |\n| Exercises | 011 |"),
            ]
            for text, number, y in [("Summary", "010", 98), ("Exercises", "011", 121)]:
                original.insert_text((42, y), text, fontsize=11)
                original.insert_text((155, y), number, fontsize=11)
            for x, top, first in [(40, 146, 12), (240, 79, 20)]:
                regions.extend(("text", (x, top + i * 18, x + 136, top + i * 18 + 14),
                                f"Chapter entry {first + i:03d}") for i in range(6))
            proposals = [Proposal(engine="mineru", version="test", kind=kind, text=value,
                                  source=SourceRef(page=1, bbox=bbox)) for kind, bbox, value in regions]
            recovered = _scan_blocks(original, Path(tmp), proposals, [])[0]
            self.assertEqual(recovered.kind, "text")
            self.assertEqual(recovered.text, "Summary 010\nExercises 011")
            self.assertEqual(recovered.sources, [proposals[0].source])
            for values in ({"directory_table_recovery": "disabled"}, {"directory_table_edge_tolerance": 0}):
                with self.subTest(values=values):
                    layout = LAYOUT.model_copy(update=values)
                    self.assertEqual(_scan_blocks(original, Path(tmp), proposals, [], layout=layout)[0].kind, "table")
            original.draw_line((41, 107), (100, 107), width=1)
            self.assertEqual(_scan_blocks(original, Path(tmp), proposals, [])[0].kind, "text")
            stricter_lines = LAYOUT.model_copy(update={"directory_table_rule_span": .35})
            self.assertEqual(_scan_blocks(original, Path(tmp), proposals, [], layout=stricter_lines)[0].kind, "table")
            original.draw_line((41, 107), (176, 107), width=1)
            protected = _scan_blocks(original, Path(tmp), proposals, [])[0]
            self.assertEqual(protected.kind, "table")
            self.assertIsNotNone(protected.asset)

    def test_scan_finds_short_left_margin_heading_with_wider_definition(self):
        with TemporaryDirectory() as tmp:
            source, work = Path(tmp) / "source.pdf", Path(tmp) / "job"
            fixture(source)
            raw = prepare(source, work, rights="Original test fixture").model_dump()
            texts = raw["pages"][0]["blocks"]
            texts[1].update(kind="heading", text="替代品：", sources=[{"page": 1, "bbox": [30, 112, 61, 122]}])
            texts[2].update(text="一种物品价格上升引起另一种物品需求增加。", sources=[{"page": 1, "bbox": [30, 123, 106, 150]}])
            for body_top in (95, 138, 151):
                with self.subTest(body_top=body_top):
                    texts[3].update(text="读者可以在经济学教材中找到替代品的定义。" * 4,
                                    sources=[{"page": 1, "bbox": [116, body_top, 418, 180]}])
                    page = Book.model_validate(raw).pages[0]
                    classify_margin_notes(page)
                    if body_top < 150:
                        self.assertEqual([[block.text for block in group] for group in note_groups(page)],
                                         [["替代品：", "一种物品价格上升引起另一种物品需求增加。"]])
                        self.assertEqual(page.blocks[3].bold_terms, ["替代品"])
                    else:
                        self.assertEqual(note_groups(page), [])
                        self.assertIsNone(page.blocks[3].bold_terms)

    def test_margin_annotations_follow_source_order_and_move_or_delete_as_a_group(self):
        with TemporaryDirectory() as tmp:
            source, work = Path(tmp) / "source.pdf", Path(tmp) / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture")
            _, term, first, definition, number = [block.id for block in book.pages[0].blocks]
            def patch(text, bbox, annotation=None):
                return {"text": text, "annotation": annotation, "sources": [{"page": 1, "bbox": bbox}]}
            marked = refine_book(work, book.revision, {1: {"edits": {
                term: patch("市场失灵：", [335, 159, 380, 171], "margin"),
                first: patch("产权：可拥有的权利。", [335, 80, 420, 125], "margin"),
                definition: patch("市场本身不能有效率地配置资源的情况。", [335, 172, 420, 192], "margin"),
                number: patch("17", [25, 110, 38, 120]),
            }}}, recover_regions=False)
            def groups(version):
                return [[block.id for block in group] for group in note_groups(version.pages[0])]
            self.assertEqual(groups(marked), [[first], [term, definition]])
            moved = revise(work, marked.revision, 1, note_action={"block": definition, "action": "up"}, manual=True)
            self.assertEqual(groups(moved), [[term, definition], [first]])
            stored = read_revision(work, moved.revision)[0]
            self.assertEqual(stored.pages[0].structure.note_groups, [[term, definition], [first]])
            notes = ET.fromstring(page_xhtml(stored, stored.pages[0])).find(".//*[@class='page-notes']")
            lines = notes.findall("./*[@class='note-group']")
            self.assertEqual([[node.get("id") for node in line.iter() if node.get("id")] for line in lines],
                             [[term, definition], [first]])
            removed = revise(work, moved.revision, 1, note_action={"block": term, "action": "delete"}, manual=True)
            self.assertEqual(groups(removed), [[first]])
            self.assertEqual(len(removed.pages[0].omissions), 2)
            restored = undo_change(work, removed.revision, 1, removed.revision)
            self.assertEqual(groups(restored), [[term, definition], [first]])
            original_order = undo_change(work, restored.revision, 1, moved.revision)
            self.assertEqual(groups(original_order), [[first], [term, definition]])
            cleaned = revise(work, original_order.revision, 1, note_action={"block": number, "action": "delete"}, manual=True)
            self.assertNotIn(number, [block.id for block in cleaned.pages[0].blocks])
            self.assertEqual(groups(cleaned), groups(original_order))

    def test_margin_definition_retains_consecutive_ocr_lines(self):
        def block(index, text, left, top, annotation=None):
            return Block(id=f"p1-{index}", text=text, kind="text", annotation=annotation,
                         sources=[SourceRef(page=1, bbox=(left, top, left + 65, top + 10))])

        term = block(1, "边际成本:", 362, 493, "margin")
        start = block(2, "额外一单位", 362, 505, "margin")
        page = Page(number=1, width=480, height=700, rotation=0, blocks=[term, start])
        other_column = block(3, "相邻栏文字", 260, 516)
        middle = block(4, "产量所带", 363, 516)
        end = block(5, "来的总成本增加量。", 362, 527)
        separate = block(6, "另一行", 362, 538)
        page.blocks.extend([other_column, middle, end, separate])
        page.structure = page_structure(page).model_copy(update={"note_groups": [[term.id, start.id]]})
        book = Book(title="边注", rights="", language="zh", revision="0"*64, source_sha256="1"*64, pages=[page])
        for structure in (page.structure, None):
            page.structure = structure
            dom = ET.fromstring(page_xhtml(book, page))
            group = dom.find(".//*[@class='note-group']")
            self.assertEqual("".join(group.itertext()), "边际成本:额外一单位产量所带来的总成本增加量。")
            for item in [term, start, middle, end]:
                self.assertEqual(len(dom.findall(f".//*[@id='{item.id}']")), 1)
                self.assertIsNotNone(group.find(f".//*[@id='{item.id}']"))
            for item in [other_column, separate]:
                self.assertIsNone(group.find(f".//*[@id='{item.id}']"))
                self.assertIsNotNone(dom.find(f".//*[@id='{item.id}']"))
        middle.text = "另一个术语:"
        self.assertEqual([[x.id for x in g] for g in note_groups(page)], [[term.id, start.id]])

    def test_single_margin_block_with_wrapped_definition(self):
        def block(key, text, bbox):
            return Block(id=key, kind="text", text=text, sources=[SourceRef(page=1, bbox=bbox)])

        term = block("p1-2", "产权:  \n个人拥有并控制\n稀缺资源的能力。", (360, 90, 430, 124))
        unmatched = block("p1-3", "其他术语：\n无对应正文。", (360, 150, 430, 180))
        body = block("p1-1", "市场经济需要实施产权制度，以便个人可以拥有和控制稀缺资源。" * 3, (50, 75, 350, 190))
        page = Page(number=1, width=460, height=650, rotation=0, blocks=[body, term, unmatched])
        classify_margin_notes(page)
        self.assertEqual([[b.text for b in g] for g in note_groups(page)], [[term.text]])
        self.assertEqual(term.text, "产权:  \n个人拥有并控制\n稀缺资源的能力。")
        self.assertEqual(body.bold_terms, ["产权"])

    def test_number_merged_with_margin_term_uses_printed_gap(self):
        with pdf.open() as doc:
            original = doc.new_page(width=480, height=690)
            box = (20, 100, 68, 112)
            original.insert_text((21,110), "25", fontsize=9)
            original.insert_text((44,110), "Tax:", fontsize=9)
            def make(index, text, box):
                return Block(id=f"p1-{index}", kind="text", reason="ocr_transcription_review",
                             sources=[SourceRef(page=1, bbox=box)], text=text)
            page = Page(number=1, width=480, height=690, rotation=0, blocks=[
                make(1, "25 Tax:", box), make(2, "A levy on income.", (42,113,107,141)),
                make(3, "Tax on income influences how a household allocates its resources.", (119,100,430,175))])
            for missing in ("ink", "body", None):
                with self.subTest(missing=missing):
                    trial = page.model_copy(deep=True)
                    if missing == "body":
                        trial.blocks[-1].text = "Another subject."
                    classify_margin_notes(trial, original=None if missing == "ink" else original)
                    if missing:
                        self.assertEqual(trial.blocks[0].text, "25 Tax:")
                        self.assertEqual(note_groups(trial), [])
                        continue
                    self.assertEqual([b.text for b in trial.blocks], ["Tax:", "A levy on income.", page.blocks[2].text, "25"])
                    self.assertEqual(trial.blocks[0].sources[0].bbox[0], trial.blocks[-1].sources[0].bbox[2])
                    classify_margin_notes(trial, original=original)
                    self.assertEqual(len(trial.blocks), 4)
                    book = Book(title="Tax", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[trial])
                    markup = ET.fromstring(page_xhtml(book, trial))
                    self.assertIsNone(markup.find(".//*[@id='p1-4']"))
                    self.assertEqual([b.id for b in note_groups(trial)[1]], ["p1-1", "p1-2"])

    def test_margin_number_with_definition_in_same_ocr_block(self):
        label = "Tax:\nA levy on income."
        for definition_x in (43, 20):
            with self.subTest(definition_x=definition_x), pdf.open() as doc:
                original = doc.new_page(width=480, height=690)
                original.insert_text((21, 110), "144", fontsize=8)
                original.insert_text((43, 110), "Tax:", fontsize=8)
                original.insert_text((definition_x, 122), "A levy on income.", fontsize=8)
                block = Block(id="p1-1", kind="text", text="144 " + label, reason="ocr_transcription_review",
                              sources=[SourceRef(page=1, bbox=(20, 100, 113, 125))])
                body = Block(id="p1-2", kind="text", text="Tax on income influences how a household allocates its resources.",
                             sources=[SourceRef(page=1, bbox=(122, 95, 430, 150))])
                page = Page(number=1, width=480, height=690, rotation=0, blocks=[block, body])
                classify_margin_notes(page, original=original)
                if definition_x == 20:
                    self.assertEqual(block.text, "144 " + label)
                    self.assertEqual(note_groups(page), [])
                    continue
                self.assertEqual(block.text, label)
                self.assertEqual(block.annotation, "margin")
                self.assertEqual(body.bold_terms, ["Tax"])
                number = page.blocks[-1]
                self.assertEqual(number.text, "144")
                self.assertLess(number.sources[0].bbox[3], 115)
                self.assertEqual(number.sources[0].bbox[2], block.sources[0].bbox[0])

    def test_circled_note_marker_keeps_prose_available_for_margin_notes(self):
        with pdf.open() as doc, TemporaryDirectory() as tmp:
            original = doc.new_page(width=480, height=690)
            text = "The original term $^{①}$ Tax also occurs here in the regular body text."
            proposals = [Proposal(engine="mineru", version="test", kind="text", text=value,
                                  source=SourceRef(page=1, bbox=bbox)) for value, bbox in [
                (text, (40,100,350,173)), ("Tax:", (363,115,385,128)),
                ("A levy.", (363,129,440,148))]]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            page = Page(number=1, width=480, height=690, rotation=0, blocks=blocks, proposals=proposals)
            classify_margin_notes(page, original=original)
            self.assertEqual(blocks[0].text, text.replace("$^{①}$", "①"))
            self.assertEqual([[b.text for b in g] for g in note_groups(page)], [["Tax:", "A levy."]])
            # Older scans may restore a body paragraph only at the review stage.
            original.draw_line((55,120), (310,120))
            complex_math = proposals[0].model_copy(update={"text": "Keep $^{x+y}$"})
            legacy = _scan_blocks(original, Path(tmp), [complex_math, *proposals[1:]], [])
            self.assertEqual(legacy[0].kind, "image")
            page = Page(number=1, width=480, height=690, rotation=0, blocks=legacy)
            book = Book(title="Tax", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[page])
            edit = {"kind": "text", "asset": None, "text": blocks[0].text, "sources": blocks[0].sources}
            _refine_page(book, page, original, Path(tmp), {"edits": {legacy[0].id: edit}}, False, LAYOUT)
            self.assertEqual([[b.text for b in g] for g in note_groups(page)], [["Tax:", "A levy."]])

    def test_early_split_margin_note_requires_an_aligned_note_for_the_same_paragraph(self):
        def block(number, text, bbox):
            return Block(id=f"p1-{number}", kind="text", text=text,
                         sources=[SourceRef(page=1, bbox=bbox)])

        for body_top, anchor_left, expected in ((115, 365, True), (115, None, False),
                                                (115, 373, False), (130, 365, False)):
            with self.subTest(body_top=body_top, anchor_left=anchor_left):
                body = block(1, "第一种是比例税，所有纳税人按相同比例纳税。"
                             "第二种是累退税，高收入纳税人支付的税收在其收入中占比较小。", (45, body_top, 356, 222))
                term = block(2, "比例税：", (365, 54, 394, 65))
                definition = block(3, "高收入纳税人和低收入纳税人按收入的相同比例纳税。", (365, 66, 439, 99))
                blocks = [body, term, definition]
                if anchor_left is not None:
                    blocks.append(block(4, "累退税：高收入纳税人缴纳的税收在收入中所占的比例较小。",
                                        (anchor_left, 135, 439, 168)))
                page = Page(number=1, width=476, height=704, rotation=0, blocks=blocks)
                classify_margin_notes(page)
                self.assertEqual(any([item.id for item in group] == [term.id, definition.id]
                                     for group in note_groups(page)), expected)
                self.assertEqual("比例税" in (body.bold_terms or ()), expected)

    def test_heading_between_margin_definition_and_its_body(self):
        def block(index, text, bbox, kind="text"):
            return Block(id=f"p1-{index}", kind=kind, text=text, sources=[SourceRef(page=1, bbox=bbox)])

        first = block(1, "收入效应:", (30, 120, 67, 128))
        definition = block(2, "原页保留的第一条释义。", (30, 129, 105, 150))
        second = block(3, "替代效应:原页保留的第二条释义。", (30, 173, 105, 209))
        heading = block(4, "收入效应与替代效应", (116, 155, 261, 169), "heading")
        body = block(5, "以下段落同时讨论收入效应与替代效应。" * 4, (116, 178, 418, 239))
        page = Page(number=1, width=460, height=700, rotation=0, blocks=[first, definition, second, heading, body])
        classify_margin_notes(page)
        self.assertEqual([[b.id for b in group] for group in note_groups(page)], [[first.id, definition.id], [second.id]])

    def test_margin_definition_overlaps_the_next_matching_paragraph(self):
        def block(index, text, bbox, kind="text"):
            return Block(id=f"p1-{index}", kind=kind, text=text, sources=[SourceRef(page=1, bbox=bbox)])

        for short, heading_matches, anchor, expected in [
                (False, False, True, True), (True, True, True, True),
                (True, False, True, False), (False, False, False, False)]:
            with self.subTest(short=short, heading_matches=heading_matches, anchor=anchor):
                note = block(1, "发信号：有信息的一方披露私人信息。", (356, 560, 428, 623))
                heading = block(2, "传递私人信息" + ("发信号" if heading_matches else ""),
                                (38, 587, 196, 601), "heading")
                body = block(3, "其中一种是发信号。" * (1 if short else 8), (57, 610, 345, 622))
                blocks = [note, heading, body]
                if anchor:
                    blocks += [block(4, "逆向选择：原注。", (356, 176, 428, 220)),
                               block(5, "本段介绍逆向选择。" * 8, (38, 175, 345, 235))]
                page = Page(number=1, width=475, height=703, rotation=0, blocks=blocks)
                classify_margin_notes(page)
                self.assertEqual(note.annotation == "margin", expected)
                self.assertEqual("发信号" in (body.bold_terms or []), expected)

    def test_concept_columns_use_printed_positions_and_stop_at_next_heading(self):
        def block(number, text, x, y, kind="text", side=None):
            return Block(id=f"p1-{number}", text=text, kind=kind, layout=side,
                         sources=[SourceRef(page=1, bbox=(x, y, x + 48, y + 12))])

        for side in (None, "column-left"):
            with self.subTest(old_middle_label=side):
                blocks = [block(1, "关键概念", 40, 60, "heading"),
                          block(2, "价格上限", 40, 80, side="column-left"),
                          block(3, "价格下限", 170, 80, side=side),
                          block(4, "税收归宿", 290, 80, side="column-right"),
                          block(5, "第二项", 170, 100),
                          block(6, "复习题", 40, 125, "heading"),
                          block(7, "第一题", 40, 145, side="column-left")]
                page = Page(number=1, width=440, height=600, rotation=0, blocks=blocks)
                book = Book(revision="0"*64, source_sha256="1"*64, title="术语", language="zh",
                            rights="Original test fixture", pages=[page])
                band = ET.fromstring(page_xhtml(book, page)).find(".//*[@class='page-band concept-columns']")
                self.assertIsNotNone(band)
                self.assertEqual([[node.text for node in lane.iter() if node.get("id")] for lane in band],
                                 [["价格上限"], ["价格下限", "第二项"], ["税收归宿"]])
                blocks[0].text = "Other terms / 任意标题"
                self.assertIn("concept-columns", page_xhtml(book, page))
                blocks[0].kind = "text"
                self.assertNotIn("concept-columns", page_xhtml(book, page))

    def test_verified_columns_keep_left_continuation_before_right_column(self):
        def block(index, side, bbox):
            return Block(id=f"p1-{index}", kind="text", text="习题", layout=side,
                         sources=[SourceRef(page=1, bbox=bbox)])

        blocks = [block(1, "column-left", (20, 20, 197, 40)), block(2, "column-right", (230, 20, 410, 40)),
                  block(3, "column-left", (20, 48, 197, 70)), block(4, None, (30, 85, 300, 105))]
        page = Page(number=1, width=440, height=600, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="双栏测试", language="zh",
                    rights="Original test fixture", pages=[page])
        dom = ET.fromstring(page_xhtml(book, page))
        band = dom.find(".//*[@class='page-band text-columns']")
        self.assertEqual([[node.get("id") for node in lane.iter() if node.get("id")] for lane in band],
                         [["p1-1", "p1-3"], ["p1-2"]])
        self.assertIsNone(band.find(".//*[@id='p1-4']"))
        source = LAYOUT.model_copy(update={"prose_columns": "source"})
        self.assertNotIn("text-columns", page_xhtml(book, page, layout=source))

    def test_scanned_article_reads_each_column_before_full_width_discussion(self):
        def block(number, text, bbox, **props):
            kind = props.pop("kind", "text")
            return Block(id=f"p1-{number}", kind=kind, text=text,
                         sources=[SourceRef(page=1, bbox=bbox)], **props)

        blocks = [
            block(2, "左栏第二段", (35, 140, 227, 199)),
            block(1, "左栏第一段", (35, 63, 227, 138)),
            block(6, "讨论题", (56, 208, 91, 221), kind="heading"),
            block(7, "1. 第一道讨论题", (56, 223, 223, 237)),
            block(4, "右栏第二段", (234, 78, 426, 138)),
            block(3, "右栏第一段", (234, 63, 370, 76)),
            block(5, "右栏第三段", (234, 140, 426, 199)),
            block(8, "2. 第二道讨论题", (56, 239, 271, 253)),
            block(10, "单栏正文第二段", (118, 400, 427, 490)),
            block(9, "单栏正文第一段", (118, 355, 427, 399)),
            block(11, "术语：页末释义", (38, 355, 114, 399), annotation="margin"),
        ]
        page = Page(number=1, width=477, height=691, rotation=0, blocks=blocks)
        rows = page_structure(page).rows
        self.assertEqual(rows[0], [["p1-1", "p1-2"], ["p1-3", "p1-4", "p1-5"]])
        self.assertEqual(rows[1], [["p1-6"]])
        self.assertEqual([[block.id for block in group] for group in note_groups(page)], [["p1-11"]])

    def test_box_coordinates_group_the_row_without_setting_element_dimensions(self):
        image_source = SourceRef(page=1, bbox=(41, 413, 82, 456))
        image = Block(id="p1-1", kind="image", sources=[image_source],
                      asset=Asset(sha256="0" * 64, media_type="image/png", source=image_source, method="render"))
        heading_sources = [SourceRef(page=1, bbox=(87, 430, 137, 444)),
                           SourceRef(page=1, bbox=(253, 431, 316, 444))]
        headings = [
            Block(id=f"p1-{index}", kind="heading", text=text, sources=[source])
            for index, (text, source) in enumerate(zip(("新闻摘录", "家庭经济学"), heading_sources, strict=True), 2)
        ]
        proposals = [Proposal(engine="mineru", version="test", kind="image",
                              source=SourceRef(page=1, bbox=(42.5, 414.5, 80.5, 454.5)))]
        body = Block(id="p1-4", kind="text", text="正文从这里开始", layout="column-left",
                     sources=[SourceRef(page=1, bbox=(42, 480, 222, 501))])
        headings[-1].layout = "column-right"
        page = Page(number=1, width=483, height=694, rotation=0,
                    blocks=[image, headings[0], body, headings[1]], proposals=proposals)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="zh",
                    rights="Original test fixture", pages=[page])

        self.assertEqual(page_structure(page).rows, [[["p1-1"], ["p1-2"], ["p1-3"]], [["p1-4"]]])
        dom = ET.fromstring(page_xhtml(book, page))
        row = dom.find(".//*[@class='page-band']")
        self.assertEqual(len(row), 3)
        self.assertTrue(all(node.get("style") is None for node in row.iter()))
        self.assertEqual(row[2][0][0].text, "家庭经济学")

        page.blocks[-1].sources = [SourceRef(page=1, bbox=(253, 457, 316, 470))]
        self.assertEqual(page_structure(page).rows[1], [["p1-3"]])

    def test_news_logo_is_preserved_as_an_image_in_a_different_book(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=420, height=620)
            candidates = []
            for kind, text, box in [
                ("header", "NEWS", (35, 83, 67, 114)),
                ("header", "News Excerpt", (72, 93, 147, 104)),
                ("header", "A separate example", (192, 93, 315, 105)),
            ]:
                original.insert_text((box[0], box[1] + 9), text, fontsize=9)
                candidates.append(Proposal(engine="mineru", version="test", kind=kind,
                                           source=SourceRef(page=1, bbox=box), text=text))
            blocks = _scan_blocks(original, Path(tmp), candidates, [])
            self.assertEqual([block.kind for block in blocks], ["image", "text", "text"])
            page = Page(number=1, width=420, height=620, rotation=0, blocks=blocks, proposals=candidates)
            book = Book(revision="0" * 64, source_sha256="1" * 64, title="Another book", language="en",
                        rights="Original test fixture", pages=[page])
            row = ET.fromstring(page_xhtml(book, page)).find(".//*[@class='page-band']")
            self.assertIsNotNone(row[0].find(".//{*}img"))
            self.assertIn("section-icon", row[0].find(".//{*}img").get("class").split())
            small_icons = LAYOUT.model_copy(update={"section_icon_display_height": 1.5})
            self.assertIn("figure img.section-icon { max-height: 1.5em;", epub_style(small_icons))
            self.assertEqual(row[-1][0][0].text, "A separate example")
            for values in ({"section_icon_recovery": "disabled"}, {"section_icon_gap": .001},
                           {"section_icon_width": .01}, {"section_icon_height": .01}):
                layout = LAYOUT.model_copy(update=values)
                self.assertNotEqual(layout.extraction_values(), LAYOUT.extraction_values())
                self.assertEqual(_scan_blocks(original, Path(tmp), candidates, [], layout=layout)[0].text, "NEWS")

            candidates[0].text = "©"
            candidates[1].text = "Otro título"
            icon, label, _ = _scan_blocks(original, Path(tmp), candidates, [])
            self.assertEqual((icon.layout, icon.kind, label.text), ("section-icon", "image", "Otro título"))
            candidates[0].kind = "text"
            self.assertEqual(_scan_blocks(original, Path(tmp), candidates, [])[0].text, "©")
            candidates[0].kind = "header"
            candidates[0].text = ""
            candidates[1].text = "案例研究"
            icon, label, _ = _scan_blocks(original, Path(tmp), candidates, [])
            self.assertEqual((icon.kind, icon.layout, label.text), ("image", "section-icon", "案例研究"))
            blank = document.new_page(width=420, height=620)
            self.assertEqual([b.text for b in _scan_blocks(blank, Path(tmp), candidates, [])],
                             ["案例研究", "A separate example"])

    def test_row_alignment_uses_page_edges_after_grouping(self):
        cases = [((147, 561), 4, "left"), ((111, 919), 4, "center"), ((150, 900), 4, "center"),
                 ((100, 850), 4, "center"), ((150, 901), 4, "right"), ((99, 850), 4, "left"),
                 ((25, 974), 4, "center"), ((25, 975), 4, "center"), ((25, 976), 4, "left"),
                 ((100, 900), 499, "center"), ((100, 900), 500, "center"),
                 ((100, 900), 501, "space-between"), ((10, 980), 501, "space-between")]
        for (left, right), gap, expected in cases:
            with self.subTest(left=left, right=right, gap=gap):
                middle = (left + right) / 2
                blocks = [Block(id=f"p1-{i}", kind="text", text=f"Block {i}",
                                sources=[SourceRef(page=1, bbox=(x0, 10, x1, 20))])
                          for i, (x0, x1) in enumerate(((left, middle - gap / 2), (middle + gap / 2, right)), 1)]
                page = Page(number=1, width=1000, height=700, rotation=0, blocks=blocks)
                book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                            rights="Original test fixture", pages=[page])
                row = ET.fromstring(page_xhtml(book, page)).find(".//*[@class='page-band']")
                self.assertEqual(row.get("data-align"), expected)
                self.assertEqual([lane[0][0].get("id") for lane in row], ["p1-1", "p1-2"])
                self.assertTrue(all(node.get("style") is None for node in row.iter()))

    def test_adjacent_text_rows_follow_shared_left_edge_until_paragraph_boundary(self):
        boxes = [(150, 20, 610, 34), (149, 40, 816, 54), (150, 60, 869, 74), (150, 80, 627, 94),
                 (150, 112, 816, 130), (106, 134, 873, 148), (107, 153, 870, 167), (106, 171, 873, 185)]
        blocks = [Block(id=f"p1-{i}", kind="text", text=f"Block {i}", sources=[SourceRef(page=1, bbox=box)])
                  for i, box in enumerate(boxes, 1)]
        page = Page(number=1, width=1000, height=700, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])
        rows = ET.fromstring(page_xhtml(book, page)).findall(".//*[@class='page-band']")
        self.assertEqual([row.get("data-align") for row in rows], ["left"] * 4 + ["center"] * 4)

    def test_column_intro_uses_source_geometry_before_top_aligning_columns(self):
        intro = "Choose from the local and international resource options below"
        rows = [
            (intro, "column-left", (72, 432, 238, 443)),
            ("Local resources", "column-left", (74, 448, 240, 475)),
            ("International resources", "column-right", (265, 470, 430, 495)),
        ]
        blocks = [Block(id=f"p1-{index}", kind="text", layout=layout, text=text,
                        sources=[SourceRef(page=1, bbox=box)])
                  for index, (text, layout, box) in enumerate(rows, 1)]
        page = Page(number=1, width=493, height=704, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Resource guide", language="en",
                    rights="Original test fixture", pages=[page])

        self.assertEqual(page_structure(page).rows, [[["p1-1"]], [["p1-2"], ["p1-3"]]])
        page.structure = page_structure(page)
        reloaded = Page.model_validate_json(page.model_dump_json())
        self.assertEqual(page_xhtml(book, reloaded), page_xhtml(book, page))

    def test_sequential_references_keep_two_reading_columns_with_uneven_rows(self):
        sections = [
            ("heading", "Contents", (40, 28, 380, 48)),
            ("heading", "First chapter", (40, 59, 125, 71)),
        ]
        for x, top, first in [(40, 78, 4), (260, 84, 10)]:
            for index in range(6):
                y = top + index * 39
                name = "Long entry\nwith a second line" if index == 0 else "Short entry"
                sections.append(("text", f"{name} {first + index:03d}", (x, y, x + 160, y + 26)))
        blocks = [
            Block(id=f"p1-{index}", kind=kind, text=text, sources=[SourceRef(page=1, bbox=box)])
            for index, (kind, text, box) in enumerate(sections, 1)
        ]
        page = Page(number=1, width=480, height=540, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])
        page.structure = page_structure(page)
        self.assertEqual(page.structure.rows, [
            [["p1-1"]],
            [[f"p1-{index}" for index in range(2, 9)], [f"p1-{index}" for index in range(9, 15)]],
        ])
        xhtml = page_xhtml(book, page)
        dom = ET.fromstring(xhtml)
        entry = dom.find(".//*[@id='p1-3']")
        self.assertEqual("".join(entry.itertext()), blocks[2].text)
        self.assertEqual(entry.find(".//*[@class='toc-number']").text, "004")
        _apply_page_source(book, page, xhtml.replace(">004</span>", ">003</span>", 1), LAYOUT)
        self.assertEqual(page.blocks[2].text, "Long entry\nwith a second line 003")

    def test_column_settings_recalculate_saved_page_rows(self):
        boxes = [(40, 40, 200, 60), (260, 40, 430, 60), (40, 110, 200, 130), (260, 110, 430, 130)]
        blocks = [Block(id=f"p1-{index}", kind="text", text=f"Block {index}",
                        sources=[SourceRef(page=1, bbox=box)])
                  for index, box in enumerate(boxes, 1)]
        page = Page(number=1, width=500, height=700, rotation=0, blocks=blocks)
        page.structure = page_structure(page)
        self.assertEqual(page.structure.rows, [[["p1-1"], ["p1-2"]], [["p1-3"], ["p1-4"]]])

        settings = LAYOUT.model_copy(update={"column_continuation_gap": .08})
        structure = page_structure(page, settings)
        self.assertEqual(structure.rows, [[["p1-1", "p1-3"], ["p1-2", "p1-4"]]])
        self.assertEqual(structure.column_continuation_gap, settings.column_continuation_gap)

        self.assertIs(page_structure(page), page.structure)

    def test_same_row_and_column_gaps_update_legacy_page_groups(self):
        blocks = [Block(id=f"p1-{index}", kind="text", text=f"Block {index}",
                        sources=[SourceRef(page=1, bbox=box)])
                  for index, box in enumerate([(10, 10, 40, 30), (41, 31, 72, 48)], 1)]
        page = Page(number=1, width=100, height=100, rotation=0, blocks=blocks,
                    structure={"rows": [[["p1-1"]], [["p1-2"]]], "column_continuation_gap": .045})
        self.assertEqual(page_structure(page).rows, [[["p1-1"]], [["p1-2"]]])
        row_layout = LAYOUT.model_copy(update={"row_overlap": -.02})
        self.assertEqual(page_structure(page, row_layout).rows, [[["p1-1"], ["p1-2"]]])
        full_layout = row_layout.model_copy(update={"column_overlap": -.02})
        self.assertEqual(page_structure(page, full_layout).rows, [[["p1-1", "p1-2"]]])
        self.assertEqual(page.structure.rows, [[["p1-1"]], [["p1-2"]]])

    def test_alignment_priority_only_changes_rendering(self):
        blocks = [Block(id=f"p1-{index}", kind="text", text=f"Block {index}",
                        sources=[SourceRef(page=1, bbox=box)])
                  for index, box in enumerate([(10, 10, 200, 30), (800, 10, 990, 30)], 1)]
        page = Page(number=1, width=1000, height=700, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])
        page.structure = page_structure(page)

        for priority, expected in [("space_between_first", "space-between"), ("wide_row_first", "left"),
                                   ("margins_only", "center")]:
            with self.subTest(priority=priority):
                layout = LAYOUT.model_copy(update={"alignment_priority": priority})
                row = ET.fromstring(page_xhtml(book, page, layout=layout)).find(".//*[@class='page-band']")
                self.assertEqual(row.get("data-align"), expected)
                self.assertIs(page_structure(page, layout), page.structure)

    def test_pdf_footer_alignment_keeps_its_page_number_and_leaves_body_rows_in_place(self):
        values = [("Body", (50, 100, 460, 140)), ("4", (70, 600, 80, 610)),
                  ("Body note", (70, 880, 360, 891)), ("Mixed with body", (380, 880, 488, 891)),
                  ("002", (60, 936, 75, 948)), ("Printed footer", (82, 936, 300, 948))]
        blocks = [Block(id=f"p1-{index}", kind="text", text=text, sources=[SourceRef(page=1, bbox=box)])
                  for index, (text, box) in enumerate(values, 1)]
        proposals = [Proposal(engine="mineru", version="test", kind=kind,
                              source=SourceRef(page=1, bbox=box))
                     for kind, box in [("page_number", values[1][1]), ("footer", values[3][1]),
                                       ("footer", (82.00003, 936, 300.00003, 948))]]
        page = Page(number=1, width=1000, height=1000, rotation=0, blocks=blocks, proposals=proposals)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])
        for alignment, expected in [("right", "right"), ("geometry", "left")]:
            for position, order in [("last", ["p1-6", "p1-5"]), ("source", ["p1-5", "p1-6"])]:
                with self.subTest(alignment=alignment, position=position):
                    layout = LAYOUT.model_copy(update={"footer_alignment": alignment, "footer_number_position": position})
                    rows = ET.fromstring(page_xhtml(book, page, layout=layout)).findall(".//*[@class='page-band']")
                    self.assertEqual([row.get("data-align") for row in rows], ["left", "left", "left", expected])
                    self.assertEqual([lane[0][0].get("id") for lane in rows[-1]], order)
                    self.assertEqual([row for row in rows if "data-footer-start" in row.attrib], [rows[-1]])
        flow = ET.fromstring(page_xhtml(book, page, layout=LAYOUT.model_copy(update={"footer_placement": "flow"})))
        self.assertIsNone(flow.find(".//*[@data-footer-placement]"))
        self.assertIsNone(flow.find(".//*[@data-footer-start]"))
        self.assertEqual(page_structure(page).rows[-1], [["p1-5"], ["p1-6"]])
        kindle = ET.fromstring(_render_page(book, page, LAYOUT, kindle=True))
        self.assertIsNone(kindle.find(".//*[@data-footer-placement]"))
        footer = kindle.find(".//{*}p[@class='kindle-footer']")
        self.assertEqual(footer.get("style"), "text-align:right")
        self.assertEqual([(child.get("id"), child.text) for child in footer],
                         [("p1-6", "Printed footer"), ("p1-5", "002")])

    def test_indent_modes_and_body_style_use_same_existing_book(self):
        texts = ["Source paragraph", "Plain paragraph", "Heading", "Publisher caption", "Hand styled", "• List item"]
        blocks = [Block(id=f"p1-{index}", kind="heading" if index == 3 else "text", text=text,
                        sources=[SourceRef(page=1, bbox=(20, index * 30, 200, index * 30 + 10))])
                  for index, text in enumerate(texts, 1)]
        blocks[0].first_line_indent = 1.4
        blocks[4].style = "text-indent:3em"
        caption = Proposal(engine="mineru", version="test", kind="captions", source=blocks[3].sources[0])
        page = Page(number=1, width=500, height=700, rotation=0, blocks=blocks, proposals=[caption])
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])
        for mode, expected in [("source", ["text-indent:1.4em", None]), ("none", [None, None]),
                               ("fixed", ["text-indent:2.5em", "text-indent:2.5em"])]:
            with self.subTest(mode=mode):
                layout = LAYOUT.model_copy(update={"indent_mode": mode, "fixed_indent": 2.5})
                nodes = ET.fromstring(page_xhtml(book, page, layout=layout)).findall(".//*[@class='flow-text']")
                self.assertEqual([node.get("style") for node in nodes], expected + [None, None, "text-indent:3em", None])
                self.assertEqual([node.text for node in nodes], texts)

        style = epub_style(LAYOUT.model_copy(update={"body_font_family": "sans-serif", "body_font_size": 1.2,
                                                     "body_line_height": 1.8, "table_layout": "auto"}))
        self.assertIn("font-family: sans-serif; font-size: 1.2em; line-height: 1.8;", style)
        self.assertIn("table-layout: auto;", style)

    def test_native_order_settings_rebuild_with_distinct_revision(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            default = prepare(source, work, rights="Original test fixture")
            layout = LAYOUT.model_copy(update={"native_column_gutter": .8})
            reordered = prepare(source, work, rights="Original test fixture", layout=layout)
            self.assertNotEqual(default.revision, reordered.revision)
            self.assertEqual([block.text for block in default.pages[0].blocks], EXPECTED)
            self.assertEqual([block.text for block in reordered.pages[0].blocks],
                             [EXPECTED[index] for index in (0, 1, 3, 2, 4)])

    def test_page_layout_keeps_columns_captions_and_notes_at_different_page_sizes(self):
        def make_page(x_scale, y_scale):
            def source(box):
                x0, y0, x1, y1 = box
                return SourceRef(page=1, bbox=(x0*x_scale, y0*y_scale, x1*x_scale, y1*y_scale))

            rows = [
                ("Left one", (40, 35, 215, 48)), ("Right one", (265, 38, 430, 53)),
                ("Left two", (40, 51, 215, 74)), ("Right two", (265, 59, 430, 76)),
                ("Image credit: Illustrations", (150, 160, 350, 172)),
                ("A resource is scarce when its supply is limited. " * 2, (100, 220, 430, 259)),
                ("scarce:", (33, 224, 88, 234)), ("In limited supply", (34, 238, 85, 251)),
            ]
            blocks = [Block(id=f"p1-{i}", kind="text", text=text, sources=[source(box)])
                      for i, (text, box) in enumerate(rows, 1)]
            figure = source((55, 91, 445, 153))
            blocks.insert(4, Block(id="p1-9", kind="image", sources=[figure],
                                   asset=Asset(sha256="0" * 64, media_type="image/png", source=figure, method="render")))
            return Page(number=1, width=500*x_scale, height=700*y_scale, rotation=0, blocks=blocks)

        expected = page_structure(make_page(1, 1)).rows
        self.assertEqual(expected[0], [["p1-1", "p1-3"], ["p1-2", "p1-4"]])
        self.assertEqual(expected[-1], [["p1-7", "p1-8"], ["p1-6"]])
        for x_scale, y_scale in ((.45, .30), (1.5, 2)):
            with self.subTest(x_scale=x_scale, y_scale=y_scale):
                self.assertEqual(page_structure(make_page(x_scale, y_scale)).rows, expected)

    def test_captioned_picture_keeps_image_and_body_outside_caption_font_rule(self):
        def source(box):
            return SourceRef(page=1, bbox=box)

        region = source((45, 490, 182, 583))
        image = Block(id="p1-1", kind="image", sources=[region],
                      asset=Asset(sha256="0" * 64, media_type="image/png", source=region, method="render"))
        rows = [("说明文字", (46, 590, 181, 610)), ("图片来源：示例", (46, 610, 173, 620)),
                ("相邻正文", (188, 485, 436, 620))]
        captions_and_body = [Block(id=f"p1-{i}", kind="text", text=text, sources=[source(box)])
                             for i, (text, box) in enumerate(rows, 2)]
        page = Page(number=1, width=490, height=700, rotation=0, blocks=[image, *captions_and_body])
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="zh",
                    rights="Original test fixture", pages=[page])

        def caption_ids(layout=LAYOUT):
            dom = ET.fromstring(page_xhtml(book, page, layout=layout))
            return [el.get("id") for el in dom.iter() if "figure-caption" in el.get("class", "").split()]

        self.assertEqual(caption_ids(), ["p1-2", "p1-3"])
        image_path = ".//*[@id='p1-1']/{*}img"
        self.assertEqual(ET.fromstring(page_xhtml(book, page)).find(image_path).get("width"), "183")
        intrinsic = LAYOUT.model_copy(update={"captioned_image_size": "intrinsic"})
        self.assertIsNone(ET.fromstring(page_xhtml(book, page, layout=intrinsic)).find(image_path).get("width"))
        linked = LAYOUT.model_copy(update={"figure_caption_detection": "linked"})
        self.assertEqual(caption_ids(linked), [])
        fitted = LAYOUT.model_copy(update={"captioned_image_size": "fit"})
        self.assertEqual(caption_ids(fitted), ["p1-2", "p1-3"])
        self.assertNotIn("picture-lane", page_xhtml(book, page, layout=fitted))
        self.assertIn(".flow-text.figure-caption { font-size: .73em", epub_style(LAYOUT.model_copy(
            update={"note_font_size": .73})))
        page.blocks[2].text = "Photo credit from another edition"
        self.assertEqual(caption_ids(), ["p1-2", "p1-3"])
        page.blocks[2].first_line_indent = 2
        self.assertEqual(caption_ids(), [])
        page.proposals = [Proposal(engine="mineru", version="test", kind="captions",
                                   source=page.blocks[1].sources[0])]
        self.assertEqual(caption_ids(), ["p1-2"])
        page.blocks[1].caption_for = image.id
        self.assertEqual(caption_ids(linked), ["p1-2"])

    def test_standalone_illustrations_and_qr_codes_share_picture_sizing(self):
        cases = [
            ("image", None, None, True),
            ("vector", None, None, True),
            ("image", "ocr_image_source_region", None, True),
            ("image", "review_source_region", "即测即评（扫码答题）", True),
            ("image", "verified_source_region", "unrelated OCR", True),
            ("image", "ocr_region_needs_review", "QR Code", False),
            ("image", "ocr_chart_source_region", None, False),
            ("image", "ocr_region_needs_review", None, False),
            ("page", "review_source_image", None, False),
        ]
        for kind, reason, label, sized in cases:
            with self.subTest(kind=kind, reason=reason, label=label):
                source = SourceRef(page=1, bbox=(20, 40, 92, 112))
                asset = Asset(sha256="0" * 64, media_type="image/png", source=source, method="render")
                block = Block(id="p1-1", kind=kind, reason=reason, label=label, sources=[source], asset=asset)
                page = Page(number=1, width=500, height=700, rotation=0, blocks=[block])
                book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="zh",
                            rights="Original test fixture", pages=[page])
                if reason in ("verified_source_region", "review_source_region"):
                    inset = SourceRef(page=1, bbox=(29, 51, 82, 104))
                    page.proposals = [Proposal(engine="mineru", version="test", kind="aside_text", source=inset)]
                dom = ET.fromstring(page_xhtml(book, page))
                self.assertEqual(dom.find(".//{*}img").get("width"), "96" if sized else None)
                self.assertNotIn("figure-caption", page_xhtml(book, page))
                if reason == "ocr_image_source_region":
                    block.reason = "review_source_region"
                    page.proposals = [Proposal(engine="mineru", version="test", kind="image", source=source)]
                    self.assertIn('width="96"', page_xhtml(book, page))
                    page.proposals.append(Proposal(engine="mineru", version="test", kind="chart", source=source))
                    self.assertNotIn('width="96"', page_xhtml(book, page))

    def test_section_icons_are_paired_by_original_coordinates(self):
        def pair(number, image_box, title_box, label):
            image_source = SourceRef(page=1, bbox=image_box)
            title_source = SourceRef(page=1, bbox=title_box)
            image = Block(id=f"p1-{number}", kind="image", sources=[image_source],
                          asset=Asset(sha256="0" * 64, media_type="image/png", source=image_source, method="render"))
            title = Block(id=f"p1-{number + 1}", kind="heading", text=label, sources=[title_source])
            return image, title

        student = pair(1, (50, 125, 70, 146), (72.5, 129, 119, 142), "学生资源")
        teacher = pair(3, (51, 348, 71, 370), (72.5, 353, 119, 366), "教师资源")
        unrelated = pair(5, (51, 400, 71, 420), (72.5, 434, 119, 448), "另起的标题")
        proposals = [
            Proposal(engine="mineru", version="test", kind="image", source=SourceRef(page=1, bbox=box))
            for box in [(51.5, 126.5, 68.5, 144.5), (52.5, 349.5, 69.5, 368.5), (52.5, 401.5, 69.5, 418.5)]
        ]
        page = Page(number=1, width=493, height=704, rotation=0,
                    blocks=[*student, *teacher, *unrelated], proposals=proposals)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="zh",
                    rights="Original test fixture", pages=[page])

        self.assertEqual(page_structure(page).rows,
                         [[["p1-1"], ["p1-2"]], [["p1-3"], ["p1-4"]], [["p1-5"]], [["p1-6"]]])
        dom = ET.fromstring(page_xhtml(book, page))
        for icon, title in (student, teacher):
            heading = next(h for h in dom.iterfind(".//{*}h1") if h.find(f"./*[@id='{icon.id}']/{{*}}img") is not None)
            self.assertEqual(heading.find(f"./*[@id='{title.id}']").text, title.text)
        self.assertEqual(dom.find(".//{*}h1[@id='p1-6']").text, "另起的标题")
        student[0].layout = "section-icon"
        student[1].kind = "text"
        page.blocks.insert(2, Block(id="p1-7", kind="text", text="课程资源",
                                   sources=[SourceRef(page=1, bbox=(145, 129, 192, 142))]))
        page.structure = None
        kindle = ET.fromstring(_render_page(book, page, LAYOUT, kindle=True))
        heading = next(p for p in kindle.iterfind(".//{*}p") if p.find("./*[@id='p1-1']/{*}img") is not None)
        self.assertEqual([node.get("id") for node in heading], ["p1-1", "p1-2", "p1-7"])

    def test_paired_header_uses_overlap_of_two_line_stacks(self):
        rows = [
            ("[NO TEXT]", (54.72, 55.69, 73.95, 74.73)),
            ("CENGAGE", (75.92, 56.40, 127.69, 66.97)),
            ("Learning", (75.92, 67.68, 118.32, 78.96)),
            ("第10版\n10th Edition", (388.48, 45.82, 453.07, 79.67)),
        ]
        sources = [SourceRef(page=1, bbox=bbox) for _, bbox in rows]
        blocks = [Block(id=f"p1-{index}", kind="text", text=text, sources=[source])
                  for index, ((text, _), source) in enumerate(zip(rows, sources, strict=True), 1)]
        proposals = [Proposal(engine="mineru", version="test", kind="header", source=source)
                     for source in sources]
        page = Page(number=1, width=493, height=705, rotation=0, blocks=blocks, proposals=proposals)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="zh",
                    rights="Original test fixture", pages=[page])

        self.assertEqual(page_structure(page).rows, [[["p1-1"], ["p1-2", "p1-3"], ["p1-4"]]])
        dom = ET.fromstring(page_xhtml(book, page))
        self.assertEqual(dom.find(".//*[@id='p1-4']").text.splitlines(), ["第10版", "10th Edition"])
        page.blocks[-1].sources = [SourceRef(page=1, bbox=(388.48, 83, 453.07, 116.85))]
        self.assertEqual(page_structure(page).rows[-1], [["p1-4"]])

    def test_imprint_remains_one_plain_text_block_and_is_editable(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            page = initial.pages[0]
            title, isbn, publisher = page.blocks[1:4]
            title_text = "书　名  A & B"
            edits = {title.id: {"text": title_text}, isbn.id: {"text": "ISBN 123"},
                     publisher.id: {"text": "出版发行 示例"}}
            book = refine_book(work, initial.revision, {1: {"edits": edits}}, recover_regions=False)
            xhtml = page_xhtml(book, book.pages[0])
            dom = ET.fromstring(xhtml)
            row = dom.find(f".//*[@id='{title.id}']")
            self.assertEqual(row.text, title_text)
            self.assertEqual(len(row), 0)
            self.assertEqual(dom.find(f".//*[@id='{publisher.id}']").text, "出版发行 示例")
            changed = revise(work, book.revision, 1, page_source=xhtml.replace("A &amp; B", "B &amp; C"))
            self.assertEqual(changed.pages[0].blocks[1].text, "书　名  B & C")

    def test_reflow_preserves_manual_alignment_with_no_coordinate_styles(self):
        rows = [
            ((15, 10, 56, 11), "Email address"),
            ((15, 12, 74.9, 13), "Telephone and fax"),
            ((15.2, 14, 46, 15), "Printer name"),
            ((21, 16, 79, 17), "Centered text"),
            ((15, 18, 40, 19), "Publisher"),
        ]
        blocks = [Block(id=f"p1-{index}", kind="text", text=text, reason="ocr_transcription_review",
                        sources=[SourceRef(page=1, bbox=box)]) for index, (box, text) in enumerate(rows, 1)]
        page = Page(number=1, width=100, height=140, rotation=0, blocks=blocks)
        book = Book(revision="0" * 64, source_sha256="1" * 64, title="Test", language="en",
                    rights="Original test fixture", pages=[page])

        dom = ET.fromstring(page_xhtml(book, page))
        lanes = dom.findall(".//*[@class='page-lane']")
        self.assertEqual(len(lanes), len(blocks))
        self.assertTrue(all(lane.get("style") is None for lane in lanes))
        page.blocks[1].style = "text-align:right"
        self.assertEqual(ET.fromstring(page_xhtml(book, page)).find(".//*[@id='p1-2']").get("style"),
                         "text-align:right")

    def test_verified_source_crop_and_reflowed_columns_and_notes(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture")
            blocks = book.pages[0].blocks
            covered = [blocks[1], blocks[2]]
            y0 = min(item.sources[0].bbox[1] for item in covered) - 1
            y1 = max(item.sources[0].bbox[3] for item in covered) + 1
            crop = {"block": covered[0].id, "cover": [covered[1].id], "bbox": [20, y0, 140, y1]}
            updated = refine_book(work, book.revision, {1: {"source_crops": [crop]}}, recover_regions=False)
            actual = updated.pages[0].blocks
            self.assertEqual([block.id for block in actual], [blocks[i].id for i in (0, 1, 3, 4)])
            self.assertEqual(actual[1].reason, "verified_source_region")
            _, assets = read_revision(work, updated.revision)
            self.assertEqual(digest_file(assets / actual[1].asset.filename), actual[1].asset.sha256)
            with self.assertRaisesRegex(ValueError, "完全位于"):
                refine_book(work, book.revision, {1: {"source_crops": [{**crop, "bbox": [20, y0, 140, y0+18]}]}},
                            recover_regions=False)

            edits = {block.id: {"layout": f"column-{column}"}
                     for block, column in zip(blocks[:3], ("left", "middle", "right"), strict=True)}
            for serial, (block, value) in enumerate(zip(blocks[3:], ("Term:", "The definition."), strict=True)):
                edits[block.id] = {"text": value, "annotation": "margin",
                                   "sources": [{"page": 1, "bbox": [340, 100+serial*14, 405, 112+serial*14]}]}
            sample = refine_book(work, book.revision, {1: {"edits": edits}}, recover_regions=False)
            parsed = ET.fromstring(page_xhtml(sample, sample.pages[0]))
            self.assertEqual([parsed.find(f".//*[@id='{block.id}']").text for block in blocks[3:]],
                             ["Term:", "The definition."])
            self.assertEqual(sample.pages[0].structure.note_groups, [[blocks[3].id, blocks[4].id]])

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
            text = "Corrected\n  continuation"
            fixed = revise(work, review.revision, 1, text_edit={"block": ids[0], "text": text})
            self.assertEqual(fixed.pages[0].blocks[0].text, text)
            self.assertEqual(fixed.pages[0].blocks[0].sources, review.pages[0].blocks[0].sources)
            self.assertIn(text, page_xhtml(fixed, fixed.pages[0]))
            self.assertIn('class="flow-text"', page_xhtml(fixed, fixed.pages[0]))
            cropped = revise(work, fixed.revision, 1, source_crops=[{"block": ids[0], "label": "Handwritten note"}])
            self.assertEqual(cropped.pages[0].blocks[0].id, ids[0])
            self.assertIsNotNone(cropped.pages[0].blocks[0].asset)
            self.assertIn('alt="Handwritten note · 1"', page_xhtml(cropped, cropped.pages[0]))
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

    def test_edit_xhtml_and_exclude_page(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            book = prepare(source, work, rights="Original test fixture")
            xhtml = page_xhtml(book, book.pages[0])
            edited = xhtml.replace('<h1 id="p1-1"', '<h1 id="p1-1" style="text-align:center"')
            fixed = revise(work, book.revision, 1, page_source=edited)
            self.assertEqual(fixed.parent_revision, book.revision)
            self.assertIn('style="text-align:center"', page_xhtml(fixed, fixed.pages[0]))
            with self.assertRaises(ValueError):
                revise(work, book.revision, 1, page_source=edited.replace("text-align:center", "background:url(x)"))
            dropped = revise(work, fixed.revision, 1, excluded=True)
            self.assertTrue(dropped.pages[0].excluded)
            with self.assertRaises(ValueError):
                revise(work, dropped.revision, 2, excluded=True)
            published = export(work, dropped.revision, JAR)
            with ZipFile(published / "book.epub") as archive:
                self.assertNotIn("EPUB/p1.xhtml", archive.namelist())
                self.assertIn("EPUB/p2.xhtml", archive.namelist())
            restored = revise(work, dropped.revision, 1, excluded=False)
            self.assertFalse(restored.pages[0].excluded)
            self.assertEqual(restored.pages[0].blocks, fixed.pages[0].blocks)

    def test_undo_only_one_correction_and_remove_its_history(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            one = revise(work, initial.revision, 1, text_edit={"block": "p1-1", "text": "Earlier correction"},
                         manual=True)
            two = revise(work, one.revision, 1, text_edit={"block": "p1-2", "text": "Independent correction"},
                         manual=True)
            three = revise(work, two.revision, 1, text_edit={"block": "p1-1", "text": "Later correction"},
                           manual=True)
            without_earlier = undo_change(work, three.revision, 1, one.revision)
            self.assertEqual(without_earlier.pages[0].blocks[0].text, "Later correction")
            final = undo_change(work, without_earlier.revision, 1, three.revision)
            self.assertEqual(final.pages[0].blocks[0], initial.pages[0].blocks[0])
            self.assertEqual(final.pages[0].blocks[1].text, "Independent correction")
            chain = review_chain(work, final.revision)
            self.assertEqual([record["id"] for record in active_page_changes(chain, 1)], [two.revision])
            self.assertEqual([record["id"] for record in latest_manual_changes(chain)], [two.revision])
            self.assertTrue(active_page_changes(chain, 1)[0]["manual"])
            self.assertEqual(read_revision(work, three.revision)[0], three)

    def test_delete_line_preserves_neighbors_and_undo_restores_blank_page(self):
        with TemporaryDirectory() as tmp:
            source, work = Path(tmp) / "source.pdf", Path(tmp) / "job"
            fixture(source)
            with pdf.open(source) as document:
                document[1].set_rotation(0)
                document.saveIncr()
            initial = prepare(source, work, rights="Original test fixture")
            block = initial.pages[0].blocks[1]
            text = "第一行\n删这一行\n最后一行"
            edited = revise(work, initial.revision, 1, text_edit={"block": block.id, "text": text}, manual=True)
            pruned = revise(work, edited.revision, 1, line_delete={"block": block.id, "start": 4, "end": 8}, manual=True)
            self.assertEqual(pruned.pages[0].blocks[1].text, "第一行\n最后一行")
            latest = next(latest_manual_changes(review_chain(work, pruned.revision)))
            self.assertEqual(describe_change(latest)["previous"], "删这一行")
            restored = undo_change(work, pruned.revision, 1, pruned.revision)
            self.assertEqual(restored.pages[0], edited.pages[0])

            only = initial.pages[1].blocks[0]
            self.assertEqual(len(initial.pages[1].blocks), 1)
            blank = revise(work, restored.revision, 2,
                           line_delete={"block": only.id, "start": 0, "end": len(only.text)}, manual=True)
            self.assertEqual(blank.pages[1].blocks, [])
            self.assertFalse(blank.pages[1].excluded)
            self.assertEqual(blank.outline[1].target, "page-2")
            self.assertEqual(blank.pages[1].omissions[-1].reason, "review_line_removed")
            # A user can publish and undo an empty page without dropping its navigation anchor.
            published = export(work, blank.revision, JAR)
            with ZipFile(published / "book.epub") as archive:
                self.assertIn(b'id="page-2"', archive.read("EPUB/p2.xhtml"))
            back = undo_change(work, blank.revision, 2, blank.revision)
            self.assertEqual(back.pages[1], initial.pages[1])
            self.assertEqual(back.outline, initial.outline)

    def test_grouped_page_layout_can_be_edited_and_undone(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            patch = {
                "p1-1": {"layout": "divided-section-title"},
                "p1-2": {"layout": "column-left"},
                "p1-3": {"layout": "column-left"},
                "p1-4": {"layout": "column-right"},
                "p1-5": {"layout": "column-right"},
            }
            arranged = revise(work, initial.revision, 1, block_edits=patch)
            xhtml = page_xhtml(arranged, arranged.pages[0])
            ns = {"h": "http://www.w3.org/1999/xhtml"}
            tree = ET.fromstring(xhtml)
            self.assertEqual(tree.find('.//h:h1[@id="p1-1"]', ns).text, EXPECTED[0])
            self.assertEqual(arranged.pages[0].structure.rows[1], [["p1-2", "p1-3"], ["p1-4", "p1-5"]])
            changed = xhtml.replace('<p id="p1-4" class="flow-text">Right first.',
                                    '<p id="p1-4" class="flow-text" style="text-align:center">Right edited.')
            edited = revise(work, arranged.revision, 1, page_source=changed)
            self.assertIn("Right edited.", page_xhtml(edited, edited.pages[0]))
            with self.assertRaises(ValueError):
                revise(work, arranged.revision, 1, page_source=changed.replace('class="page-lane"', 'class="page-lane" onclick="invalid()"', 1))
            reverted = undo_change(work, edited.revision, 1, arranged.revision)
            self.assertEqual([block.layout for block in reverted.pages[0].blocks], [None] * 5)
            self.assertIn("Right edited.", page_xhtml(reverted, reverted.pages[0]))
            self.assertEqual(reverted.pages[1], initial.pages[1])

    def test_book_standard_can_be_undone_per_page(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            verified = refine_book(work, initial.revision, {
                1: {"edits": {"p1-1": {"text": "Verified chapter heading"}}},
                2: {"edits": {"p2-1": {"kind": "text", "asset": None, "text": "A rotated page."}}},
            })
            self.assertEqual(verified.pages[1].blocks[0].text, "A rotated page.")
            restored = undo_change(work, verified.revision, 1, verified.revision)
            self.assertEqual(restored.pages[0], initial.pages[0])
            self.assertEqual(restored.pages[1], verified.pages[1])
            chain = review_chain(work, restored.revision)
            self.assertEqual(active_page_changes(chain, 1), [])
            self.assertEqual([record["id"] for record in active_page_changes(chain, 2)], [verified.revision])
            self.assertEqual(list(latest_manual_changes(chain)), [])

            automated = revise(work, verified.revision, 1, text_edit={"block": "p1-2", "text": "Scripted change"})
            manual = revise(work, automated.revision, 1, text_edit={"block": "p1-3", "text": "Manual change"},
                            manual=True)
            chain = review_chain(work, manual.revision)
            self.assertEqual([record["id"] for record in latest_manual_changes(chain, 1)], [manual.revision])
            self.assertEqual(list(latest_manual_changes(chain, 2)), [])
            restored = undo_change(work, manual.revision, 1, manual.revision)
            self.assertEqual(restored.pages, automated.pages)
            self.assertEqual(list(latest_manual_changes(review_chain(work, restored.revision))), [])

    def test_legacy_manual_history_excludes_scripted_page_changes(self):
        chain = [
            {"id": "frontmatter", "page": 1, "source_crops": [{"before": "p1-1", "label": "版次"}]},
            {"id": "layout", "page": 1, "block_edits": {"p1-1": {"layout": "divided-section-title"}}},
            {"id": "batch", "pages": {"1": {}, "2": {}}},
            {"id": "crop", "page": 1, "source_crops": [{"block": "p1-1", "label": "原文局部图像"}]},
            {"id": "text", "page": 2, "text_edit": {"block": "p2-1", "text": "Corrected"}},
            {"id": "reverted", "page": 2, "page_source_edited": True},
            {"id": "undo", "page": 2, "reverts": "reverted"},
            {"id": "custom", "page": 2, "manual": True, "source_crops": [{"label": "公式"}]},
        ]
        self.assertEqual([record["id"] for record in latest_manual_changes(chain)], ["custom", "text", "crop"])
        self.assertEqual([record["id"] for record in latest_manual_changes(chain, 1)], ["crop"])

    def test_refined_contents_and_annotation_styles(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            book = refine_book(work, initial.revision, {1: {"edits": {
                "p1-1": {"bold_terms": ["title"]},
                "p1-2": {"text": "A long contents entry\nwith a second line 004", "align_page_numbers": True},
                "p1-3": {"annotation": "footnote"},
            }}}, outline=[{"level": 1, "title": "Chapter", "target": "p1-1"}])
            xhtml = page_xhtml(book, book.pages[0])
            dom = ET.fromstring(xhtml)
            self.assertEqual(book.outline[0].source, book.pages[0].blocks[0].sources[0])
            self.assertEqual(dom.find(".//{*}strong").text, "title")
            self.assertEqual(dom.find(".//*[@id='p1-2']").text, "A long contents entry\nwith a second line 004")
            self.assertEqual(dom.find(".//*[@id='p1-3']").get("class"), "flow-text")
            edited = revise(work, book.revision, 1, page_source=xhtml.replace("second line 004", "second line 005"))
            self.assertIn("second line 005", page_xhtml(edited, edited.pages[0]))

    def test_page_notes_footer_and_joined_paragraph_order(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, work = root / "source.pdf", root / "job"
            fixture(source)
            initial = prepare(source, work, rights="Original test fixture")
            page = initial.pages[0]
            leading, following = page.blocks[1:3]
            book = refine_book(work, initial.revision, {1: {
                "edits": {"p1-4": {"annotation": "margin"}, "p1-5": {"folio": "number"}},
                "join_text": [[leading.id, following.id]],
            }}, recover_regions=False)
            merged = book.pages[0].blocks[1]
            self.assertEqual(merged.text, leading.text + following.text)
            self.assertEqual(merged.sources, leading.sources + following.sources)
            xhtml = page_xhtml(book, book.pages[0])
            dom = ET.fromstring(xhtml)
            bands = dom.find(".//*[@class='page-layout']")
            self.assertEqual(bands[-2].get("class"), "page-notes")
            self.assertIsNotNone(bands[-2].find(".//*[@id='p1-4']"))
            self.assertIsNotNone(bands[-1].find(".//*[@id='p1-5']"))
            for block in book.pages[0].blocks:
                self.assertEqual(len(dom.findall(f".//*[@id='{block.id}']")), 1)
            layout = type(LAYOUT)(note_position="after_footer", note_flow="continuous",
                                  note_wrap="preserve_breaks", note_font_size=.75)
            custom = ET.fromstring(page_xhtml(book, book.pages[0], layout=layout))
            self.assertEqual(custom.find(".//*[@class='page-layout']")[-1].get("class"), "page-notes")
            css = epub_style(layout)
            self.assertIn(".page-notes { font-size: .75em; }", css)
            self.assertIn(".note-group { display: inline; }", css)
            self.assertIn("white-space: pre-wrap; overflow-wrap: anywhere", css)

    def test_omit_only_standalone_numeric_margin_notes(self):
        def block(n, text, x, y, width=25, **roles):
            return Block(id=f"p1-{n}", kind="text", text=text, **roles,
                         sources=[SourceRef(page=1, bbox=(x, y, x + width, y + 10))])
        blocks = [block(1, "A paragraph beside a printed margin number.", 60, 60, 230),
                  block(2, "１２３４", 6, 60, 18), block(3, "123*", 6, 100, annotation="margin"),
                  block(4, "017", 5, 370, folio="number"), block(5, "22", 330, 200, annotation="footnote"),
                  block(6, "Term:", 325, 105, annotation="margin"),
                  block(7, "42", 325, 117, annotation="margin"), block(8, "0", 325, 150, annotation="margin"),
                  block(9, "12", 65, 78), block(10, r"1\*", 7, 60, 12),
                  block(11, "* 编者注", 6, 330, annotation="footnote"),
                  block(12, "1* 见正文", 5, 210, annotation="margin")]
        page = Page(number=1, width=400, height=400, rotation=0, blocks=blocks)
        book = Book(title="Numbers", rights="", language="en", revision="0"*64, source_sha256="0"*64,
                    pages=[page], outline=[{"source":blocks[7].sources[0], "target":"p1-8", "level":1, "title":"Page"}])
        html = page_xhtml(book, page)
        root = ET.fromstring(html)
        for n in (2, 3, 10):
            self.assertIsNone(root.find(f".//*[@id='p1-{n}']"))
        self.assertIsNone(root.find(".//*[@id='p1-8']").text)
        for n in (1, 4, 5, 6, 7, 9, 11, 12):
            self.assertEqual(root.find(f".//*[@id='p1-{n}']").text, blocks[n-1].text)
        _apply_page_source(book, page, html.replace("A paragraph", "The paragraph"), LAYOUT)
        self.assertTrue(blocks[0].text.startswith("The paragraph"))
        kept = page_xhtml(book, page, layout=LAYOUT.model_copy(update={"numeric_margin_notes":"keep"}))
        self.assertIn("１２３４", kept)
        self.assertIn(r"1\*", kept)
        self.assertIn("123*", kept)
        self.assertEqual(ET.fromstring(kept).find(".//*[@id='p1-8']").text, "0")

    def test_lower_margin_number_above_a_separate_printed_folio(self):
        def block(index, text, box):
            return Block(id=f"p1-{index}", kind="text", text=text, sources=[SourceRef(page=1, bbox=box)])

        for left_side in (False, True):
            with self.subTest(left_side=left_side):
                def bounds(x0, y0, x1, y1):
                    return (480 - x1, y0, 480 - x0, y1) if left_side else (x0, y0, x1, y1)
                amount = block(1, "7美元", bounds(383, 610, 409, 622))
                number = block(2, "151", bounds(443, 611, 456, 620))
                label = block(3, "第7章 市场效率", bounds(294, 640, 417, 650))
                folio = block(4, "157", bounds(423, 641, 438, 650))
                blocks = [amount, number, label, folio]
                proposals = [Proposal(engine="mineru", version="test", kind=kind, source=b.sources[0], text=b.text)
                             for b, kind in zip(blocks, ["text", "page_number", "footer", "page_number"])]
                page = Page(number=1, width=480, height=700, rotation=0, blocks=blocks, proposals=proposals)
                book = Book(title="数字边码", rights="", language="zh", revision="0"*64, source_sha256="1"*64, pages=[page])
                dom = ET.fromstring(page_xhtml(book, page))
                self.assertIsNone(dom.find(".//*[@id='p1-2']"))
                for b in (amount, label, folio):
                    self.assertEqual(dom.find(f".//*[@id='{b.id}']").text, b.text)
                keep = LAYOUT.model_copy(update={"numeric_margin_notes": "keep"})
                self.assertIn("151", page_xhtml(book, page, layout=keep))
                chart = Proposal(engine="mineru", version="test", kind="chart", source=number.sources[0])
                page.proposals = [*proposals, chart]
                self.assertIn("151", page_xhtml(book, page))
                page.proposals = [q for q in proposals if q.kind != "footer"]
                self.assertIn("151", page_xhtml(book, page))

    def test_plain_ocr_number_beside_section_icon_outside_printed_folio(self):
        entries = [("194", "text", (23, 274, 36, 283)), ("202", "page_number", (41, 633, 58, 643)),
                   ("经济学原理", "footer", (62, 633, 201, 643))]
        blocks, proposals = [], []
        for index, (text, kind, box) in enumerate(entries, 1):
            source = SourceRef(page=1, bbox=box)
            blocks.append(Block(id=f"p1-{index}", kind="text", text=text, sources=[source]))
            proposals.append(Proposal(engine="mineru", version="test", kind=kind, source=source, text=text))
        source = SourceRef(page=1, bbox=(40, 255, 81, 299))
        asset = Asset(sha256="2"*64, media_type="image/png", source=source, method="render")
        icon = Block(id="p1-4", kind="image", sources=[source], asset=asset, layout="section-icon")
        page = Page(number=1, width=477, height=696, rotation=0, blocks=[*blocks, icon], proposals=proposals)
        book = Book(title="边码", rights="", language="zh", revision="0"*64, source_sha256="1"*64, pages=[page])

        def renders(layout=LAYOUT):
            dom = ET.fromstring(page_xhtml(book, page, layout=layout))
            self.assertEqual(dom.find(".//*[@id='p1-2']").text, "202")
            self.assertIsNotNone(dom.find(".//*[@id='p1-4']"))
            return dom.find(".//*[@id='p1-1']") is not None

        self.assertFalse(renders())
        self.assertTrue(renders(LAYOUT.model_copy(update={"numeric_margin_notes": "keep"})))
        icon.layout = None
        self.assertTrue(renders())
        icon.layout = "section-icon"
        page.proposals = proposals[:2]
        self.assertTrue(renders())

    def test_number_beside_a_section_heading_uses_the_body_column_edges(self):
        def block(index, kind, text, bounds):
            return Block(id=f"p1-{index}", kind=kind, text=text, sources=[SourceRef(page=1, bbox=bounds)])
        heading = block(1, "heading", "4.1 市场与竞争", (40, 200, 145, 215))
        paragraph = block(2, "text", "This paragraph introduces the market and its participants.", (40, 230, 350, 275))
        number = block(3, "text", "62", (448, 204, 458, 212))
        folio = block(4, "text", "069", (448, 643, 463, 653))
        page = Page(number=1, width=480, height=700, rotation=0, blocks=[heading, paragraph, number, folio])
        book = Book(title="Markets", rights="", language="en", revision="0"*64, source_sha256="1"*64, pages=[page])
        def renders(layout=LAYOUT):
            dom = ET.fromstring(page_xhtml(book, page, layout=layout))
            self.assertEqual(dom.find(".//*[@id='p1-4']").text, "069")
            self.assertEqual(dom.find(".//*[@id='p1-1']").text, heading.text)
            return dom.find(".//*[@id='p1-3']") is not None
        self.assertFalse(renders())
        self.assertTrue(renders(LAYOUT.model_copy(update={"numeric_margin_notes": "keep"})))
        page.proposals = [Proposal(engine="mineru", version="test", kind="chart",
                                   source=SourceRef(page=1, bbox=(410, 190, 468, 288)))]
        self.assertTrue(renders())
        page.proposals = []
        paragraph.sources = [SourceRef(page=1, bbox=(40, 230, 460, 275))]
        self.assertTrue(renders())  # Inside the paragraph's column, beyond the short title.
        paragraph.sources = [SourceRef(page=1, bbox=(40, 370, 350, 420))]
        self.assertTrue(renders())  # An unrelated paragraph further down the page.

    def test_page_note_types_and_existing_ocr_revision(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            original = document.new_page(width=440, height=520)
            regions = [("text", (40, 100, 280, 140), "Body paragraph."),
                       ("text", (310, 100, 410, 120), "A margin note."),
                       ("footnotes", (40, 310, 200, 340), "Figure credit."),
                       ("page_footnote", (40, 445, 290, 470), "* Original footnote.")]
            proposals = [Proposal(engine="mineru", version="test", kind=kind, text=text,
                                  source=SourceRef(page=1, bbox=box)) for kind, box, text in regions]
            blocks = _scan_blocks(original, Path(tmp), proposals, [])
            blocks[1].annotation = "margin"
            self.assertEqual(blocks[-1].annotation, "footnote")
            page = Page(number=1, width=440, height=520, rotation=0, blocks=blocks, proposals=proposals)
            book = Book(title="Notes", rights="", language="en", revision="0"*64, source_sha256="0"*64, pages=[page])
            for legacy in (False, True):
                if legacy:
                    blocks[-1].annotation = None
                    page.structure = page_structure(page).model_copy(update={"note_groups": [["p1-2"]]})
                dom = ET.fromstring(page_xhtml(book, page))
                section = dom.find(".//*[@class='page-notes']")
                self.assertEqual([n.get("id") for n in section.iter() if "id" in n.attrib], ["p1-2", "p1-4"])
                self.assertEqual([n.get("id") for n in dom.iter() if n.tag.endswith("}p")],
                                 ["p1-1", "p1-3", "p1-2", "p1-4"])

    def test_native_small_marked_footnote(self):
        with TemporaryDirectory() as tmp, pdf.open() as document:
            root = Path(tmp)
            page = document.new_page(width=440, height=520)
            page.insert_text((40, 90), "An ordinary body paragraph.", fontsize=12)
            page.insert_text((40, 440), "* Original page note.", fontsize=9)
            page.insert_text((40, 490), "Copyright 2026", fontsize=9)
            document.save(root / "original.pdf")
            book = prepare(root / "original.pdf", root / "work", rights="Test fixture")
            self.assertEqual([[block.text for block in group] for group in note_groups(book.pages[0])],
                             [["* Original page note."]])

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

    def test_scanned_page_reflows_when_ocr_is_selected(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            book = prepare(BENCHMARK, work, rights="OpenStax CC BY 4.0, attribution on source pages",
                           adapters=[("mineru", ROOT / ".cache/mineru-result.zip")], prefer_ocr=True)
            self.assertEqual([block.text for block in book.pages[25].blocks], [
                "Scanned observation sheet",
                "A cart rolls five metres in two seconds.",
                "Report the measured values before computing the result.",
            ])
            self.assertTrue(all(block.reason == "ocr_transcription_review" for block in book.pages[25].blocks))
            self.assertTrue(any(block.kind == "vector" and block.asset.method == "vector"
                                for block in book.pages[24].blocks))
            published = export(work, book.revision, JAR)
            self.assertIn("No errors or warnings", (published / "epubcheck.txt").read_text())
            with ZipFile(published / "book.epub") as archive:
                page = ET.fromstring(archive.read("EPUB/p26.xhtml"))
                self.assertIsNone(page.find(".//{*}img"))
                self.assertIn("A cart rolls five metres in two seconds.", "".join(page.itertext()))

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
