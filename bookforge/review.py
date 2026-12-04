"""Page-local review history and replay of retained changes."""

import json
import re

from .ir import OmittedRegion, Page
from .notes import edit_note


def review_chain(workspace, revision):
    records = []
    seen = set()
    while revision:
        if revision in seen or not re.fullmatch(r"[0-9a-f]{64}", revision):
            raise ValueError("修正记录版本无效")
        seen.add(revision)
        path = workspace / "revisions" / revision / "review.json"
        if not path.is_file():
            break
        record = json.loads(path.read_text(encoding="utf-8"))
        records.append({**record, "id": revision, "created_at": path.stat().st_mtime})
        revision = record["parent"]
    return list(reversed(records))


def _applies_to_page(record, page):
    return record.get("page") == page or str(page) in record.get("pages", {})


def active_page_changes(chain, page):
    reverted = {record["reverts"] for record in chain if "reverts" in record and _applies_to_page(record, page)}
    return [({**record, "page": page} if "pages" in record else record)
            for record in chain if _applies_to_page(record, page)
            and record["id"] not in reverted and "reverts" not in record]


def _is_manual_change(record):
    if "page" not in record or "reverts" in record:
        return False
    if "manual" in record:
        return record["manual"] is True
    # Older workbench actions did not store their origin. Match the operations it offered.
    crops = record.get("source_crops") or []
    preview_crop = (len(crops) == 1 and crops[0].get("block")
                    and crops[0].get("label") == "原文局部图像")
    return any((record.get("text_edit"), record.get("page_source_edited"),
                record.get("order") is not None, record.get("excluded") is not None,
                record.get("use_source_image"), preview_crop))


def latest_manual_changes(chain, page=None):
    """Yield the active manual corrections for the workbench, newest first."""
    reverted = {(record["reverts"], record["page"]) for record in chain if "reverts" in record}
    for record in reversed(chain):
        if (_is_manual_change(record) and (page is None or record["page"] == page)
                and (record["id"], record["page"]) not in reverted):
            yield record


def describe_change(record):
    block, content, mode = None, "", "review"
    previous = record.get("previous_text") or ""
    if edit := record.get("text_edit"):
        title, block, content = "文字修正", edit["block"], edit["text"]
    elif edit := record.get("line_delete"):
        title, block = "删除此行", edit["block"]
        previous = record["removed_text"]
    elif edit := record.get("note_action"):
        block = edit["block"]
        title = "删除注释" if edit["action"] == "delete" else "注释位置调整"
        content = {"up": "上移", "down": "下移", "delete": "整条移除"}[edit["action"]]
    elif crops := record.get("source_crops"):
        title = "原图调整"
        if len(crops) == 1:
            block = crops[0].get("block")
        content = "、".join(crop["label"] for crop in crops if crop.get("label"))
    elif record.get("page_source_edited"):
        title, mode = "源码修改", "source"
    elif record.get("block_edits"):
        title = "页面排版和文字校正"
    elif record.get("excluded") is not None:
        title, mode = ("删除页" if record["excluded"] else "恢复页"), "page"
    elif record.get("order") is not None:
        title = "阅读顺序调整"
    else:
        title = "保留整页原图"
    return {"id": record["id"], "page": record["page"], "block": block, "mode": mode, "title": title,
            "content": content[:150], "previous": previous[:150],
            "created_at": record["created_at"]}


def delete_line(page, edit, *, expected_text=None):
    block = next((item for item in page.blocks if item.id == edit["block"]), None)
    if page.excluded or block is None or not block.text:
        raise ValueError("请在预览中选择需要删除的文字行")
    text, start, end = block.text, edit["start"], edit["end"]
    if expected_text is not None and text != expected_text:
        raise ValueError("此位置还有依赖这条记录的修改，请先撤销较新的记录")
    if not 0 <= start < end <= len(text) or not text[start:end].strip():
        raise ValueError("删除范围须包含当前文字行")
    removed = text[start:end]
    if start == 0 or text[start - 1] == "\n":
        if end < len(text) and text[end] == "\n":
            end += 1
        elif end == len(text) and start > 0:
            start -= 1
    remaining = text[:start] + text[end:]
    if remaining.strip():
        block.text = remaining
    else:
        page.omissions.extend(OmittedRegion(source=source, reason="review_line_removed")
                              for source in block.sources if source.page == page.number)
        page.blocks.remove(block)
        page.note_order = [identifier for identifier in page.note_order if identifier != block.id]
    return text, removed


def _merge_blocks(current, before, after):
    previous = {block["id"]: block for block in before}
    modified = {block["id"]: block for block in after}
    removed = previous.keys() - modified.keys()
    retained = {block["id"]: block for block in current if block["id"] not in removed}
    for identifier, updated in modified.items():
        if identifier not in previous:
            retained[identifier] = updated
        else:
            reference = previous[identifier]
            delta = {key: value for key, value in updated.items() if reference.get(key) != value}
            if delta and (identifier not in retained or retained[identifier]["kind"] != reference["kind"]):
                raise ValueError("此位置还有依赖这条记录的修改，请先撤销较新的记录")
            if "text" in delta:
                delta["reason"] = updated["reason"]
            if delta:
                retained[identifier] = {**retained[identifier], **delta}
    if list(previous) != list(modified):
        ordered = [identifier for identifier in modified if identifier in retained]
        # A cancelled reorder or restore may leave unrelated blocks in the current page.
        for index, item in enumerate(current):
            identifier = item["id"]
            if identifier in retained and identifier not in ordered:
                ordered.insert(min(index, len(ordered)), identifier)
        return [retained[identifier] for identifier in ordered]
    return list(retained.values())


def replay_page(workspace, chain, page, skip):
    # An unreviewed page adopted from a later scan has a new undo baseline.
    for index in range(len(chain) - 1, -1, -1):
        if page in chain[index].get("adopted_pages", ()):
            chain = chain[index + 1:]
            break
    events = [record for record in chain if _applies_to_page(record, page) and "reverts" not in record]
    active = active_page_changes(chain, page)
    if not any(record["id"] == skip for record in active):
        raise ValueError("此页没有这条可撤销的修正记录")

    def snapshot(revision):
        directory = workspace / "revisions" / revision
        book = json.loads((directory / "bookir.json").read_text(encoding="utf-8"))
        stored = next((item for item in book["pages"] if item["number"] == page), None)
        if stored is None:
            raise ValueError("修正记录中的原 PDF 页不存在")
        value = Page.model_validate(stored)
        for block in value.blocks:
            if block.asset:
                name = block.asset.filename
                paths[name] = directory / "assets" / name
        return value.model_dump(mode="json", exclude={"structure"})

    paths = {}
    base = snapshot(events[0]["parent"])
    for record in active:
        if record["id"] == skip:
            continue
        if edit := record.get("line_delete"):
            current = Page.model_validate(base)
            delete_line(current, edit, expected_text=record["previous_text"])
            base = current.model_dump(mode="json")
            continue
        if edit := record.get("note_action"):
            current = Page.model_validate(base)
            edit_note(current, edit["block"], edit["action"])
            base = current.model_dump(mode="json")
            continue
        before, after = snapshot(record["parent"]), snapshot(record["id"])
        base["blocks"] = _merge_blocks(base["blocks"], before["blocks"], after["blocks"])
        for field in ("style", "excluded", "omissions", "note_order"):
            if before[field] != after[field]:
                base[field] = after[field]
    return Page.model_validate(base), paths
