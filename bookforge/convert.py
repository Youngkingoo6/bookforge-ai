"""Restartable conversion and EPUBCheck-gated local publishing."""

from collections import Counter
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as XML

import pymupdf as pdf

from .adapters import ENGINES, read_document, unreadable_ocr_text
from .epub import page_xhtml, write_epub
from .extract import (ALLOWED_TEXT, _fallback, _image, _padded, build_book, digest_file, inspect_pdf,
                      ocr_source_crop, omit_solid_ocr_region, only_solid_ocr_regions, scan_text)
from .ir import Block, Book, OmittedRegion, OutlineEntry, SourceRef
from .layout_settings import LAYOUT
from .notes import classify_margin_notes, edit_note, margin_number_ids, page_without_numeric_margin_notes
from .review import active_page_changes, delete_line, replay_page, review_chain
from .scan_layout import page_structure, survey_panel_crops

EXTRACTOR_VERSION = "40"
EXPORTER_VERSION = "61"
STYLE_VALUES = {
    "text-align": r"left|right|center|justify|start|end",
    "font-weight": r"normal|bold|[1-9]00",
    "font-style": r"normal|italic|oblique",
    "white-space": r"normal|pre|pre-line|pre-wrap",
    "color": r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|black|white|gray|red|blue|green|navy",
    "background-color": r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|transparent|black|white|gray",
}
LENGTH_STYLE = {"width", "max-width", "font-size", "text-indent", "margin-left", "margin-right", "margin-top",
                "margin-bottom", "padding-left", "padding-right", "padding-top", "padding-bottom", "line-height"}


def _key(*values):
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@contextmanager
def _lock(workspace):
    workspace.mkdir(parents=True, exist_ok=True)
    with (workspace / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_bookir(directory, book, layout):
    for page in book.pages:
        page.structure = page_structure(page, layout)
    _json(directory / "bookir.json", book.model_dump(mode="json"))


def _assets(book):
    return {block.asset.filename: block.asset.sha256 for page in book.pages
            for block in page.blocks if block.asset}


def _asset_location(workspace, revision, names):
    path = workspace / "revisions" / revision / "assets"
    for name in names:
        if not (path / name).is_file() or digest_file(path / name) != names[name]:
            raise ValueError(f"Invalid asset {name} inside revision {revision}")
    return path


def read_revision(workspace, revision):
    if not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError("Invalid revision")
    book = Book.model_validate_json((workspace / "revisions" / revision / "bookir.json").read_bytes())
    if book.revision != revision or digest_file(workspace / "source.pdf") != book.source_sha256:
        raise ValueError("Invalid BookIR or original PDF for revision")
    return book, _asset_location(workspace, revision, _assets(book))


def _report(book):
    reasons = [{"page": page.number, "block": block.id, "kind": block.kind, "reason": block.reason,
                "bbox": block.sources[0].bbox}
               for page in book.pages for block in page.blocks if block.asset and block.reason]
    counts = Counter(block.kind for page in book.pages for block in page.blocks)
    return {"revision": book.revision, "source_sha256": book.source_sha256, "pages": len(book.pages),
            "source_page_count": book.pdf_page_count,
            "outline_items": len(book.outline), "export_blocks": dict(counts),
            "pages_with_reflowable_text": sum(not page.excluded and any(block.text is not None for block in page.blocks)
                                              for page in book.pages),
            "excluded_pages": [page.number for page in book.pages if page.excluded],
            "omitted_regions": [item.model_dump(mode="json") for page in book.pages for item in page.omissions],
            "proposal_count": sum(len(page.proposals) for page in book.pages),
            "ocr_text_blocks": sum(block.reason == "ocr_transcription_review"
                                   for page in book.pages for block in page.blocks), "fallbacks": reasons}


def _replace_directory(staging, target):
    if target.exists():
        target.rename(staging.parent / "replaced")
    staging.rename(target)


def prepare(source, workspace, *, rights, language="en", title=None, adapters=(), prefer_ocr=False,
            preserve_table_images=False, page_ranges=None, layout=LAYOUT):
    source, workspace = Path(source), Path(workspace)
    if rights and (not rights.strip() or any(ord(char) < 32 for char in rights)):
        raise ValueError("Invalid rights metadata")
    if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language):
        raise ValueError("A BCP 47 language tag is required")
    source_hash = digest_file(source)
    sidecars = [(engine, Path(path)) for engine, path in adapters]
    if any(engine not in ENGINES for engine, _ in sidecars):
        raise ValueError("Unknown parser")
    fingerprints = [(engine, digest_file(path)) for engine, path in sidecars]
    label = title or source.stem
    selection = (page_ranges,) if page_ranges else ()
    revision = _key("extract", EXTRACTOR_VERSION, layout.grouping_values(), layout.extraction_values(),
                    pdf.pymupdf_version, source_hash,
                    title, label, language, rights, fingerprints, prefer_ocr, preserve_table_images, *selection)
    with _lock(workspace):
        stored = workspace / "source.pdf"
        if not stored.exists():
            with TemporaryDirectory(dir=workspace) as tmp:
                copy = Path(tmp) / "source.pdf"
                shutil.copyfile(source, copy)
                if digest_file(copy) != source_hash:
                    raise ValueError("Source PDF changed during ingestion")
                with pdf.open(copy) as document:
                    inspect_pdf(document)
                copy.replace(stored)
        if digest_file(stored) != source_hash:
            raise ValueError("Workspace belongs to a different source PDF")
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        revisions = workspace / "revisions"
        revisions.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            candidates = []
            for (engine, path), (_, expected_hash) in zip(sidecars, fingerprints, strict=True):
                candidates.append((engine, read_document(path, engine)))
                if digest_file(path) != expected_hash:
                    raise ValueError(f"{engine} output changed during ingestion")
            book = build_book(stored, assets, revision=revision, source_hash=source_hash,
                              title=title, default_title=label, language=language, rights=rights,
                              candidates=candidates, prefer_ocr=prefer_ocr, preserve_table_images=preserve_table_images,
                              page_ranges=page_ranges, layout=layout)
            with pdf.open(stored) as original:
                for page in book.pages:
                    source_page = original[page.number - 1] if prefer_ocr else None
                    if prefer_ocr and any((block.reason or "").startswith("ocr_") for block in page.blocks):
                        if crops := survey_panel_crops(page):
                            _apply_verified_crops(book, page, source_page, assets, crops)
                    classify_margin_notes(page, original=source_page)
            keep = _assets(book)
            for asset in assets.iterdir():
                if asset.name not in keep:
                    asset.unlink()
            _write_bookir(directory, book, layout)
            _json(directory / "quality.json", _report(book))
            _replace_directory(directory, revisions / revision)
        return book


def _rescan_outline(reference, pages):
    """Keep the reviewed navigation tied to its original PDF regions across OCR segmentation changes."""
    original = {page.number: page for page in reference.pages}
    outline = []
    for entry in reference.outline:
        number = entry.source.page
        page = pages[number]
        if page == original[number] or entry.target == f"page-{number}":
            outline.append(entry)
            continue
        source_block = next((b for b in original[number].blocks if b.id == entry.target), None)
        candidates = [b.id for b in page.blocks if source_block and b.kind == source_block.kind
                      and b.sources == source_block.sources]
        target = candidates[0] if len(candidates) == 1 else f"page-{number}"
        outline.append(entry.model_copy(update={"target": target}))
    return outline


def restore_reviewed_layout(workspace, previous, scan, *, layout=LAYOUT):
    """Combine a new extraction with the accepted pages of the same original PDF."""
    workspace = Path(workspace)
    if scan.revision == previous:
        return scan
    with _lock(workspace):
        prior, prior_assets = read_revision(workspace, previous)
        prior = prior.without_unselected_pages()
        fresh = scan.without_unselected_pages()
        old_pages = {page.number: page for page in prior.pages}
        pages = {page.number: page for page in fresh.pages}
        if (prior.source_sha256 != fresh.source_sha256 or prior.pdf_page_count != fresh.pdf_page_count
                or old_pages.keys() != pages.keys()):
            raise ValueError("原 PDF 或识别范围已变化，无法恢复原项目校订")
        chain = review_chain(workspace, previous)
        if prior.parent_revision and (not chain or chain[-1]["parent"] != prior.parent_revision):
            raise ValueError("原校订记录不完整，无法恢复排版")
        if not chain:
            return scan
        base, _ = read_revision(workspace, chain[0]["parent"])
        if base.parent_revision:
            raise ValueError("校订历史缺少原始识别版本，无法恢复排版")
        keep = {n for n in pages if active_page_changes(chain, n)}
        for n in keep:
            old, new = old_pages[n], pages[n]
            if (old.width, old.height, old.rotation) != (new.width, new.height, new.rotation):
                raise ValueError(f"第 {n} 页的原页坐标已变化，无法恢复校订")
            pages[n] = old
        # A batch review can supply an explicit outline, including an empty one.
        keep_outline = any("pages" in record for record in chain) or bool(keep and prior.outline)
        reference = prior if keep_outline else fresh
        outline = _rescan_outline(reference, pages)
        adopted = [n for n in pages if n not in keep and pages[n] != old_pages[n]]
        if not adopted and outline == prior.outline:
            return prior

        revision = _key("restore-reviewed-layout", 1, previous, fresh.revision, layout.grouping_values())
        if (workspace / "revisions" / revision).is_dir():
            return read_revision(workspace, revision)[0]
        book = Book.model_validate({**fresh.model_dump(exclude={"pages", "outline"}), "pages": list(pages.values()),
                                    "outline": outline, "parent_revision": previous, "revision": revision})
        scan_assets = workspace / "revisions" / scan.revision / "assets"
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            reviewed_assets = _assets(prior)
            for name in _assets(book):
                source = prior_assets if name in reviewed_assets else scan_assets
                os.link(source / name, assets / name)
            _write_bookir(directory, book, layout)
            _json(directory / "quality.json", _report(book))
            _json(directory / "review.json", {"parent": previous, "scan_revision": scan.revision,
                                              "adopted_pages": adopted})
            _replace_directory(directory, workspace / "revisions" / revision)
        return book


def _run(command, log, timeout):
    with log.open("wb") as stream:
        subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=timeout)


def _apply_crops(page, source_page, assets, crops, *, automatic=False):
    for crop in crops:
        target = crop.get("block")
        before = crop.get("before")
        index = next((i for i, block in enumerate(page.blocks) if block.id == (target or before)), None)
        if (target or before) and index is None:
            raise ValueError("Unknown review block")
        if crop.get("bbox") is not None:
            rect = pdf.Rect(crop["bbox"])
        else:
            rect = pdf.Rect()
            for source in page.blocks[index].sources:
                if source.page == page.number:
                    rect |= pdf.Rect(source.bbox)
        if rect.is_empty or not source_page.rect.contains(rect):
            raise ValueError("Review region is outside the original page")
        asset = _image(source_page, rect, assets, dpi=216)
        number = max((int(block.id.rsplit("-", 1)[1]) for block in page.blocks), default=0) + 1
        reason = "verified_source_region" if automatic else "review_source_region"
        layout = crop.get("layout", page.blocks[index].layout if target else None)
        block = Block(id=target or f"p{page.number}-{number}", kind="image", sources=[asset.source],
                      asset=asset, reason=reason, label=crop.get("label"),
                      layout=layout, annotation=crop.get("annotation", page.blocks[index].annotation if target else None),
                      style=_inline_style(crop["style"]) if crop.get("style") else None)
        if target:
            if page.blocks[index].kind == "page":
                raise ValueError("A whole-page fallback must be changed as a page")
            page.blocks[index] = block
        else:
            if any(existing.kind == "page" for existing in page.blocks):
                raise ValueError("A region cannot be added to a whole-page fallback")
            page.blocks.insert(len(page.blocks) if index is None else index, block)


def _absorb_blocks(book, page, target, redundant):
    page.blocks = [block for block in page.blocks if block.id not in redundant]
    for entry in book.outline:
        if entry.target in redundant:
            entry.target = target


def _apply_verified_crops(book, page, source_page, assets, crops):
    for crop in crops:
        covered = set(crop.get("cover", ()))
        target = crop.get("block")
        if target:
            rect = pdf.Rect(crop["bbox"])
            blocks = {block.id: block for block in page.blocks}
            if target in covered or (covered | {target}) - blocks.keys():
                raise ValueError("原图区域合并引用无效")
            if crop.get("trim"):
                asset = blocks[target].asset
                if covered or not asset or not pdf.Rect(asset.source.bbox).contains(rect):
                    raise ValueError("去除图像边缘时须在同一原图范围内裁切")
            elif any(blocks[key].folio or not all((rect + (-2, -2, 2, 2)).contains(pdf.Rect(source.bbox))
                   for source in blocks[key].sources) for key in covered | {target}):
                raise ValueError("只可合并完全位于保留原图区域内的内容块")
        elif covered:
            raise ValueError("被原图合并的区域需要一个保留的锚点")
        _apply_crops(page, source_page, assets, [crop], automatic=True)
        _absorb_blocks(book, page, target, covered)


def _apply_confirmed_duplicates(book, page, duplicates):
    blocks = {block.id: block for block in page.blocks}
    for target, redundant in duplicates.items():
        if target in redundant or ({target} | set(redundant)) - blocks.keys():
            raise ValueError("重复文字的区域引用无效")
        for key in redundant:
            block = blocks[key]
            if not block.text or block.folio or any(source not in blocks[target].sources for source in block.sources):
                raise ValueError("合并重复文字必须保留原区域")
        _absorb_blocks(book, page, target, redundant)


def _inline_style(source):
    parts = []
    for raw in source.split(";"):
        if not raw.strip():
            continue
        key, _, value = raw.partition(":")
        key, value = key.strip().lower(), value.strip().lower()
        pattern = STYLE_VALUES.get(key)
        if key in LENGTH_STYLE:
            pattern = r"-?(?:\d{1,3}(?:\.\d{1,3})?|\.\d{1,3})(?:em|rem|px|pt|%)?|auto|normal"
        if not pattern or not re.fullmatch(pattern, value):
            raise ValueError(f"不支持或无效的内联样式：{key[:40]}")
        parts.append(f"{key}:{value}")
    return ";".join(parts)


def _tree_signature(element):
    return (element.tag, element.attrib, (element.text or "").strip(),
            [(_tree_signature(child), (child.tail or "").strip()) for child in element])


def _editable_structure(element, block_ids):
    if element.get("id") in block_ids:
        return element.tag, {key: value for key, value in element.attrib.items() if key != "style"}
    return (element.tag, element.attrib, (element.text or "").strip(),
            [(_editable_structure(child, block_ids), (child.tail or "").strip()) for child in element])


def _apply_page_source(book, page, source, layout):
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", source, re.I):
        raise ValueError("源码不支持外部文档或实体")
    try:
        original, edited = (XML.fromstring(value) for value in (page_xhtml(book, page, layout=layout), source))
    except XML.ParseError as error:
        raise ValueError(f"XHTML 语法错误：{error}") from error
    before_head, before_body = list(original)
    if (edited.tag != original.tag or edited.attrib != original.attrib or len(edited) != 2
            or _tree_signature(edited[0]) != _tree_signature(before_head)):
        raise ValueError("请保留 XHTML 根元素和 head，只编辑 body 内的文字和样式")
    body = edited[1]
    visible_blocks = page_without_numeric_margin_notes(page, layout).blocks
    block_ids = {block.id for block in visible_blocks}
    body_style = body.attrib.pop("style", "")
    before_body.attrib.pop("style", None)
    if _editable_structure(body, block_ids) != _editable_structure(before_body, block_ids):
        raise ValueError("请保留原有页码锚点和内容块；删除页请使用删页按钮")
    page.style = _inline_style(body_style)
    original_blocks = {node.get("id"): node for node in before_body.iter() if node.get("id") in block_ids}
    edited_blocks = {node.get("id"): node for node in body.iter() if node.get("id") in block_ids}
    for block in visible_blocks:
        before, changed = original_blocks[block.id], edited_blocks[block.id]
        before_style = before.attrib.get("style", "")
        after_style = changed.attrib.get("style", "")
        if before_style != after_style:
            block.style = _inline_style(after_style)
        if block.text is not None:
            if before.get("class") == "toc-lines":
                before_markup = [(node.tag, node.attrib) for node in list(before.iter())[1:]]
                changed_markup = [(node.tag, node.attrib) for node in list(changed.iter())[1:]]
                if changed_markup and changed_markup != before_markup:
                    raise ValueError("请保留目录条目的 XHTML 结构，或直接输入纯文本")
                value = "".join(changed.itertext())
            elif block.bold_terms and len(changed):
                parts = [changed.text or ""]
                terms = []
                for word in changed:
                    if word.tag != "{http://www.w3.org/1999/xhtml}strong" or word.attrib or len(word):
                        raise ValueError("术语加粗应使用 strong 标签")
                    value = word.text or ""
                    if not value.strip():
                        raise ValueError("加粗术语不能为空")
                    terms.append(value)
                    parts.extend((value, word.tail or ""))
                value = "".join(parts)
                block.bold_terms = terms
            else:
                if len(changed):
                    raise ValueError("文字块只能编辑纯文本、换行和内联样式")
                value = changed.text or ""
            if not value.strip() or ALLOWED_TEXT.search(value):
                raise ValueError("文字块只能编辑纯文本、换行和内联样式")
            if block.text != value:
                block.text = value
                block.reason = "review_text_correction"
        elif _tree_signature(changed)[2:] != _tree_signature(before)[2:]:
            raise ValueError("图片和表格只允许编辑外层内联样式")


def _apply_block_edits(book, page, edits):
    """Apply a verified, source-bound patch from a local review."""
    by_id = {block.id: block for block in page.blocks}
    if not edits or edits.keys() - by_id.keys():
        raise ValueError("修正引用了不存在的内容块")
    for identifier, patch in edits.items():
        if patch is None:
            del by_id[identifier]
            continue
        if "id" in patch:
            raise ValueError("修正必须保留原内容块的 ID")
        if "style" in patch:
            patch = {**patch, "style": _inline_style(patch["style"])}
        by_id[identifier] = Block.model_validate({**by_id[identifier].model_dump(), **patch})
    page.blocks = list(by_id.values())
    headings = {block.text: block.id for block in page.blocks if block.kind == "heading"}
    for entry in book.outline:
        if entry.source.page == page.number and entry.title in headings:
            entry.target = headings[entry.title]


def revise(workspace, parent, page_number, *, order=None, use_source_image=False, text_edit=None,
           source_crops=None, excluded=None, page_source=None, block_edits=None, note_action=None,
           line_delete=None, manual=False, layout=LAYOUT):
    """Commit an explicit review operation against an immutable source revision."""
    if sum((order is not None, use_source_image, text_edit is not None, bool(source_crops),
            excluded is not None, page_source is not None, block_edits is not None, note_action is not None,
            line_delete is not None)) != 1:
        raise ValueError("Select one review operation")
    workspace = Path(workspace)
    edit = [text_edit, source_crops] if text_edit or source_crops else []
    if excluded is not None or page_source is not None:
        edit = [excluded, page_source]
    if block_edits is not None:
        edit = ["block-edits", block_edits]
    if note_action is not None:
        edit = ["note-action", note_action]
    if line_delete is not None:
        edit = ["line-delete", line_delete]
    layout_values = layout.model_dump() if page_source is not None else layout.grouping_values()
    revision = _key("review", EXTRACTOR_VERSION, layout_values, parent,
                    page_number, order, use_source_image, manual, *edit)
    with _lock(workspace):
        book, parent_assets = read_revision(workspace, parent)
        book = book.without_unselected_pages()
        page = book.page_by_number(page_number)
        if page is None:
            raise ValueError("该页不在项目的转换范围内")
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        if order is not None and (len(order) != len(page.blocks) or
                                  set(order) != {block.id for block in page.blocks}):
            raise ValueError("Reading order must include every block on the page exactly once")
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            previous_text = None
            removed_text = None
            if use_source_image:
                with pdf.open(workspace / "source.pdf") as original:
                    page.blocks = _fallback(original[page_number - 1], assets, "review_source_image")
                page.note_order = []
                for entry in book.outline:
                    if entry.source.page == page_number:
                        entry.target = page.blocks[0].id
            elif order is not None:
                by_id = {block.id: block for block in page.blocks}
                page.blocks = [by_id[identifier] for identifier in order]
            elif text_edit is not None:
                block = next((block for block in page.blocks if block.id == text_edit["block"]), None)
                value = text_edit["text"].replace("\r\n", "\n").replace("\r", "\n")
                if block is None or block.text is None or not value.strip() or ALLOWED_TEXT.search(value):
                    raise ValueError("A correction must contain valid text and reference a text block on the page")
                previous_text = block.text
                block.text = value
                block.reason = "review_text_correction"
            elif line_delete is not None:
                previous_text, removed_text = delete_line(page, line_delete)
                if not any(block.id == line_delete["block"] for block in page.blocks):
                    for entry in book.outline:
                        if entry.target == line_delete["block"]:
                            entry.target = f"page-{entry.source.page}"
            elif excluded is not None:
                if excluded and sum(not item.excluded for item in book.pages) <= 1:
                    raise ValueError("电子书至少要保留一页")
                page.excluded = excluded
            elif page_source is not None:
                _apply_page_source(book, page, page_source, layout)
            elif block_edits is not None:
                _apply_block_edits(book, page, block_edits)
            elif note_action is not None:
                protected = {entry.target for entry in book.outline if entry.source.page == page_number}
                if note_action["action"] == "delete":
                    previous_text = next((block.text for block in page.blocks if block.id == note_action["block"]), None)
                if page.excluded or not edit_note(page, note_action["block"], note_action["action"], protected):
                    raise ValueError("此处无法移动或删除")
            else:
                with pdf.open(workspace / "source.pdf") as original:
                    _apply_crops(page, original[page_number - 1], assets, source_crops)
            page.structure = None
            book.parent_revision = parent
            book.revision = revision
            book = Book.model_validate(book.model_dump())
            for name in _assets(book):
                if not (assets / name).exists():
                    os.link(parent_assets / name, assets / name)
            _write_bookir(directory, book, layout)
            _json(directory / "quality.json", _report(book))
            _json(directory / "review.json", {"parent": parent, "page": page_number, "order": order,
                                               "manual": manual,
                                               "use_source_image": use_source_image,
                                               "text_edit": text_edit, "previous_text": previous_text,
                                               "source_crops": source_crops,
                                               "excluded": excluded, "page_source_edited": page_source is not None,
                                               "block_edits": block_edits, "note_action": note_action,
                                               "line_delete": line_delete, "removed_text": removed_text})
            _replace_directory(directory, workspace / "revisions" / revision)
        return book


def _refine_page(book, page, original, assets, confirmed, recover_regions, layout):
    edits = dict(confirmed.get("edits", {}))
    protected = [pdf.Rect(block.asset.source.bbox) for block in page.blocks if block.asset
                 and block.reason != "ocr_region_needs_review"]
    omissions = []
    solid = {}
    for block in page.blocks if recover_regions else ():
        assigned = edits.get(block.id, {})
        if (assigned is None or set(assigned) - {"layout", "style"}
                or block.id in confirmed.get("retain", ())):
            continue
        if (block.reason == "ocr_transcription_review" and block.text and len(block.sources) == 1
                and unreadable_ocr_text(block.text)):
            source = block.sources[0]
            bounds = pdf.Rect(source.bbox)
            if omit_solid_ocr_region(original, bounds, layout):
                solid[block.id] = source
            else:
                edits[block.id] = {**assigned, **ocr_source_crop(original, bounds, assets, "text"), "text": None,
                                   "folio": None, "caption_for": None, "first_line_indent": None,
                                   "align_page_numbers": None, "bold_terms": None}
            continue
        if not block.asset or block.reason not in {"ocr_region_needs_review", "ocr_image_source_region"}:
            continue
        rect = pdf.Rect(block.asset.source.bbox)
        matches = [proposal for proposal in page.proposals
                   if (rect & pdf.Rect(proposal.source.bbox)).get_area() >= .95 * pdf.Rect(proposal.source.bbox).get_area()]
        if block.reason == "ocr_region_needs_review" and len(matches) == 1:
            candidate = matches[0]
            bounds = pdf.Rect(candidate.source.bbox)
            if value := scan_text(candidate, page.width, source_page=original):
                if not any((graphic & bounds).get_area() >= .5 * bounds.get_area() for graphic in protected):
                    edits[block.id] = {**assigned, "kind": "text", "text": value, "asset": None, "sources": [candidate.source],
                                       "reason": "ocr_transcription_review"}
                    continue
        # New scans test the proposal itself, before adding the crop's safety margin.
        bounds = pdf.Rect(matches[0].source.bbox) if len(matches) == 1 else rect
        if len(matches) == 1 and rect != _padded(bounds, original):
            bounds = rect
        if omit_solid_ocr_region(original, bounds, layout):
            solid[block.id] = SourceRef(page=page.number, bbox=tuple(bounds))
    if solid and len(solid) == len(page.blocks):
        if only_solid_ocr_regions(original, list(solid.values()), layout):
            omissions.append(OmittedRegion(source=SourceRef(page=page.number, bbox=tuple(original.rect)),
                                           reason="blank_scan"))
        elif confirmed:
            # Keep the original anchors for the caller's explicit page operations.
            solid.clear()
        else:
            # A failed full-page recognition must still preserve ink outside the proposals.
            page.blocks = _fallback(original, assets, "ocr_no_recoverable_regions")
            for entry in book.outline:
                if entry.target in solid:
                    entry.target = f"page-{page.number}"
            page.note_order = []
            return {"reflowed": 0, "omitted": 0, "blank": False, "preserved": 1, "changed": True}
    for identifier, source in solid.items():
        edits[identifier] = None
        omissions.append(OmittedRegion(source=source, reason="decorative_color_block"))
    if solid:
        page.note_order = [key for key in page.note_order if key not in solid]
        for entry in book.outline:
            if entry.target in solid:
                entry.target = f"page-{page.number}"
        for block in page.blocks:
            if block.caption_for in solid:
                block.caption_for = None
    for block in page.blocks:
        if block.id not in solid and block.id in edits and edits[block.id] is None:
            if not block.asset or block.kind not in ("image", "vector"):
                raise ValueError(f"只能从此处省略经确认的装饰图块：{block.id}")
            reason = "decorative_icon" if block.reason == "review_preserved_icon" else "decorative_color_block"
            omissions.append(OmittedRegion(source=block.asset.source, reason=reason))
    omissions.extend(OmittedRegion.model_validate(item) for item in confirmed.get("omissions", ()))
    restored_text = any(b.asset and (edits.get(b.id) or {}).get("text") for b in page.blocks)
    if edits:
        _apply_block_edits(book, page, edits)
    if number_ids := set(confirmed.get("omit_margin_numbers", ())):
        protected = {entry.target for entry in book.outline if entry.source.page == page.number}
        if number_ids - set(margin_number_ids(page, include_annotations=True)) or number_ids.intersection(protected):
            raise ValueError(f"第 {page.number} 页包含未确认的页边辅助编号")
        removed = [block for block in page.blocks if block.id in number_ids]
        if len(removed) == len(page.blocks):
            raise ValueError(f"第 {page.number} 页至少要保留一个内容块")
        omissions.extend(OmittedRegion(source=source, reason="redundant_margin_number")
                         for block in removed for source in block.sources)
        page.blocks = [block for block in page.blocks if block.id not in number_ids]
        page.note_order = [key for key in page.note_order if key not in number_ids]
    if duplicates := confirmed.get("duplicates"):
        _apply_confirmed_duplicates(book, page, duplicates)
    crops = confirmed.get("source_crops", ())
    if crops:
        _apply_verified_crops(book, page, original, assets, crops)
    for insertion in confirmed.get("insertions", ()):
        before = insertion["before"]
        index = next(i for i, block in enumerate(page.blocks) if block.id == before)
        serial = max(int(block.id.rsplit("-", 1)[1]) for block in page.blocks) + 1
        page.blocks.insert(index, Block(id=f"p{page.number}-{serial}", **insertion["block"]))
    joins = confirmed.get("join_text", ())
    for identifiers in joins:
        by_id = {block.id: block for block in page.blocks}
        if len(identifiers) < 2 or len(set(identifiers)) != len(identifiers) or set(identifiers) - by_id.keys():
            raise ValueError(f"第 {page.number} 页的段落合并引用无效")
        blocks = [by_id[identifier] for identifier in identifiers]
        if any(block.kind != "text" or block.annotation or block.folio or block.caption_for for block in blocks):
            raise ValueError(f"第 {page.number} 页只能合并正文文本块")
        first, *continuations = blocks
        first.text = "".join(block.text for block in blocks)
        first.sources = [source for block in blocks for source in block.sources]
        first.bold_terms = list(dict.fromkeys(term for block in blocks for term in (block.bold_terms or ()))) or None
        absorbed = {block.id for block in continuations}
        page.blocks = [block for block in page.blocks if block.id not in absorbed]
        for entry in book.outline:
            if entry.target in absorbed:
                entry.target = first.id
    if prefix := confirmed.get("prefix"):
        by_id = {block.id: block for block in page.blocks}
        if len(prefix) != len(set(prefix)) or set(prefix) - by_id.keys():
            raise ValueError(f"第 {page.number} 页的阅读顺序引用无效")
        page.blocks = [by_id.pop(identifier) for identifier in prefix] + list(by_id.values())
    if title := confirmed.get("outline_title"):
        target = next(block.id for block in page.blocks if block.text == title)
        for entry in book.outline:
            if entry.source.page == page.number and entry.title == title:
                entry.target = target
    if confirmed.get("blank"):
        if any(block.text or block.cells for block in page.blocks):
            raise ValueError(f"第 {page.number} 页含有可重排内容，不能作为空白页省略")
        page.excluded = True
        omissions.append(OmittedRegion(source=SourceRef(page=page.number, bbox=(0, 0, page.width, page.height)),
                                       reason="blank_scan"))
    if restored_text and not page.excluded:
        classify_margin_notes(page, original=original)
    page.omissions.extend(omissions)
    return {"reflowed": sum(edit is not None and edit.get("text") is not None for edit in edits.values())
                       + len(confirmed.get("insertions", ())),
            "omitted": len(omissions), "blank": bool(confirmed.get("blank")),
            "preserved": len(crops) + sum(1 for edit in edits.values() if edit and
                                          (edit.get("asset") or (edit.get("reason") or "").startswith("review_preserved_"))),
            "changed": bool(edits or omissions or duplicates or crops or confirmed.get("insertions")
                            or joins or confirmed.get("prefix"))}


def refine_book(workspace, parent, confirmed, *, outline=None, recover_regions=True, layout=LAYOUT):
    """Review every source page and commit one reversible, source-bound book revision."""
    workspace = Path(workspace)
    inputs = () if outline is None else (outline,)
    if not recover_regions:
        inputs += ("layout-only",)
    revision = _key("conversion-standard", "2", EXTRACTOR_VERSION, layout.grouping_values(),
                    layout.unreadable_region, parent, confirmed, *inputs)
    with _lock(workspace):
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        prior, parent_assets = read_revision(workspace, parent)
        book = prior.without_unselected_pages()
        if confirmed.keys() - {page.number for page in book.pages}:
            raise ValueError("全书修订页码超出范围")
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            changes = {}
            with pdf.open(workspace / "source.pdf") as original:
                for page in book.pages:
                    if page.excluded or (not recover_regions and page.number not in confirmed):
                        continue
                    result = _refine_page(book, page, original[page.number - 1], assets, confirmed.get(page.number, {}),
                                          recover_regions, layout)
                    if result.pop("changed"):
                        page.structure = None
                        changes[str(page.number)] = result
            if outline is not None:
                targets = {block.id: block.sources[0] for page in book.pages for block in page.blocks if not page.excluded}
                targets.update({f"page-{page.number}": SourceRef(page=page.number, bbox=(0, 0, page.width, page.height))
                                for page in book.pages if not page.excluded})
                try:
                    entries = [OutlineEntry(level=item["level"], title=item["title"],
                                            target=item["target"], source=targets[item["target"]]) for item in outline]
                except KeyError as error:
                    raise ValueError(f"目录项引用无效：{error}") from error
                outline_changed = entries != book.outline
                book.outline = entries
            else:
                outline_changed = False
            if (book is prior and not changes and not outline_changed
                    and all(page_structure(page, layout) is page.structure for page in book.pages)):
                return book
            book.parent_revision, book.revision = parent, revision
            book = Book.model_validate(book.model_dump())
            for name in _assets(book):
                if not (assets / name).exists():
                    os.link(parent_assets / name, assets / name)
            _write_bookir(directory, book, layout)
            _json(directory / "quality.json", {**_report(book), "standard_review": {
                "pages_scanned": len(book.pages), "changes": changes, "outline_entries": len(book.outline),
            }})
            record = {"parent": parent, "pages": changes}
            page_crops = {n: patch["source_crops"] for n, patch in confirmed.items() if patch.get("source_crops")}
            if page_crops:
                record["page_crops"] = page_crops
            _json(directory / "review.json", record)
            _replace_directory(directory, workspace / "revisions" / revision)
            return book


def undo_change(workspace, parent, page_number, change, *, layout=LAYOUT):
    workspace = Path(workspace)
    revision = _key("undo-change", EXTRACTOR_VERSION, layout.grouping_values(), parent, page_number, change)
    with _lock(workspace):
        book, parent_assets = read_revision(workspace, parent)
        book = book.without_unselected_pages()
        if book.page_by_number(page_number) is None:
            raise ValueError("修正页超出原书范围")
        try:
            return read_revision(workspace, revision)[0]
        except (OSError, ValueError):
            pass
        chain = review_chain(workspace, parent)
        page, historical_assets = replay_page(workspace, chain, page_number, change)
        book.pages = [page if current.number == page_number else current for current in book.pages]
        by_id = {block.id: block for block in page.blocks}
        page_anchor = f"page-{page_number}"
        record = next(record for record in chain if record["id"] == change)
        if (edit := record.get("line_delete")) and edit["block"] in by_id and any(
                entry.target == f"page-{entry.source.page}" for entry in book.outline):
            original, _ = read_revision(workspace, record["parent"])
            restored = [entry for entry in original.outline if entry.target == edit["block"]]
            for entry in book.outline:
                if entry.target == f"page-{entry.source.page}" and any(
                        old.source == entry.source and old.title == entry.title and old.level == entry.level
                        for old in restored):
                    entry.target = edit["block"]
        for entry in book.outline:
            if entry.source.page == page_number and entry.target not in by_id and entry.target != page_anchor:
                entry.target = next((block.id for block in page.blocks if block.text == entry.title),
                                    page.blocks[0].id if page.blocks else page_anchor)
        book.parent_revision, book.revision = parent, revision
        book = Book.model_validate(book.model_dump())
        with TemporaryDirectory(dir=workspace) as tmp:
            directory = Path(tmp) / "revision"
            assets = directory / "assets"
            assets.mkdir(parents=True)
            for name, digest in _assets(book).items():
                source = parent_assets / name
                if not source.is_file():
                    source = historical_assets.get(name)
                    if source is None or digest_file(source) != digest:
                        raise ValueError("修正记录的原图资源无法校验")
                os.link(source, assets / name)
            _write_bookir(directory, book, layout)
            _json(directory / "quality.json", _report(book))
            _json(directory / "review.json", {"parent": parent, "page": page_number, "reverts": change})
            _replace_directory(directory, workspace / "revisions" / revision)
        return book


def export(workspace, revision, epubcheck, *, kindle=False, layout=LAYOUT, author=""):
    workspace, epubcheck = Path(workspace), Path(epubcheck).resolve()
    validator = digest_file(epubcheck)
    calibre_version = subprocess.check_output(["ebook-convert", "--version"]).splitlines()[0].decode() if kindle else ""
    author = author.strip()
    key = _key("export", EXPORTER_VERSION, layout.model_dump(), revision, validator, calibre_version, kindle, author)
    with _lock(workspace):
        book, assets = read_revision(workspace, revision)
        root = workspace / "exports"
        root.mkdir(exist_ok=True)
        target = root / key
        expected = {"book.epub", "epubcheck.txt"}
        if kindle:
            expected.update(("book.azw3", "calibre.txt"))
        try:
            manifest = json.loads((target / "manifest.json").read_text())
            if (manifest["revision"] == revision and set(manifest["files"]) == expected
                    and all(digest_file(target / name) == digest for name, digest in manifest["files"].items())):
                return target
        except (OSError, ValueError, KeyError, TypeError):
            pass
        diagnostics = workspace / "failures"
        diagnostics.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=workspace) as tmp:
            staging = Path(tmp) / "export"
            staging.mkdir()
            omitted_margin_numbers = write_epub(book, assets, staging / "book.epub", layout=layout, author=author)
            try:
                _run(["java", "-jar", str(epubcheck), "--failonwarnings", str(staging / "book.epub")],
                     staging / "epubcheck.txt", 180)
                if kindle:
                    kindle_epub = Path(tmp) / "kindle.epub"
                    write_epub(book, assets, kindle_epub, layout=layout, author=author, kindle=True)
                    _run(["java", "-jar", str(epubcheck), "--failonwarnings", str(kindle_epub)],
                         staging / "kindle-epubcheck.txt", 180)
                    _run(["ebook-convert", str(kindle_epub), str(staging / "book.azw3")],
                         staging / "calibre.txt", 300)
            except (OSError, subprocess.SubprocessError):
                for name in ("epubcheck.txt", "kindle-epubcheck.txt", "calibre.txt"):
                    if (staging / name).exists():
                        (staging / name).replace(diagnostics / f"{key}-{name}")
                raise
            if kindle:
                log = staging / "epubcheck.txt"
                with log.open("a") as report:
                    report.write("\nKindle conversion source:\n" + (staging / "kindle-epubcheck.txt").read_text())
                (staging / "kindle-epubcheck.txt").unlink()
            _json(staging / "manifest.json", {"revision": revision, "author": author, "validator_sha256": validator,
                 "omitted_margin_numbers": omitted_margin_numbers,
                 "calibre": calibre_version, "files": {name: digest_file(staging / name) for name in sorted(expected)}})
            _replace_directory(staging, target)
        return target
