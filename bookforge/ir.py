"""Validated BookIR contract for source-bound conversion."""

from math import isfinite
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, StringConstraints, model_validator


Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Region = tuple[float, float, float, float]
PageNumber = Annotated[int, Field(ge=1)]
Media = Literal["image/png", "image/jpeg", "image/svg+xml"]
BlockId = Annotated[str, StringConstraints(pattern=r"^p[1-9][0-9]*-[1-9][0-9]*$")]
PageAnchor = Annotated[str, StringConstraints(pattern=r"^page-[1-9][0-9]*$")]
Column = Literal["column-left", "column-middle", "column-right"]
SectionTitle = Literal["section-title", "divided-section-title"]
COLUMN_LAYOUTS = get_args(Column)
SECTION_TITLES = get_args(SectionTitle)


class SourceRef(BaseModel):
    page: PageNumber
    bbox: Region
    object_ref: int | None = None

    @model_validator(mode="after")
    def ordered_bounds(self):
        x0, y0, x1, y1 = self.bbox
        if not all(map(isfinite, self.bbox)) or x0 < 0 or y0 < 0 or x0 >= x1 or y0 >= y1:
            raise ValueError("Invalid source rectangle")
        return self


class Asset(BaseModel):
    sha256: Digest
    media_type: Media
    source: SourceRef
    method: Literal["original", "render", "vector"]
    dpi: Annotated[int, Field(ge=1)] | None = None

    @property
    def filename(self):
        extension = {"image/png": "png", "image/jpeg": "jpg", "image/svg+xml": "svg"}[self.media_type]
        return f"{self.sha256}.{extension}"


class Block(BaseModel):
    id: BlockId
    kind: Literal["text", "heading", "image", "vector", "table", "formula", "page"]
    sources: Annotated[list[SourceRef], Field(min_length=1)]
    text: str | None = None
    cells: list[list[str]] | None = None
    asset: Asset | None = None
    reason: str | None = None
    label: str | None = None
    first_line_indent: Annotated[float, Field(ge=0, le=4)] | None = None
    style: str | None = None
    align_page_numbers: bool | None = None
    bold_terms: list[str] | None = None
    annotation: Literal["margin", "footnote"] | None = None
    folio: Literal["label", "number"] | None = None
    caption_for: BlockId | None = None
    layout: Column | SectionTitle | Literal["section-icon", "survey-panel"] | None = None

    @model_validator(mode="after")
    def valid_representation(self):
        if sum(value is not None for value in (self.text, self.cells, self.asset)) != 1:
            raise ValueError("A block needs exactly one export representation")
        if self.asset and self.asset.source not in self.sources:
            raise ValueError("Asset source is missing from its block")
        if self.text is not None and (self.kind not in ("text", "heading") or not self.text.strip()):
            raise ValueError("Text representation needs a text or heading block")
        if (self.align_page_numbers or self.bold_terms) and self.text is None:
            raise ValueError("Text layout requires text")
        if (self.folio or self.caption_for) and self.text is None:
            raise ValueError("A page footer or caption requires text")
        if self.bold_terms and any(not term.strip() for term in self.bold_terms):
            raise ValueError("Bold terms must contain text")
        if self.cells is not None and (self.kind != "table" or not self.cells or not self.cells[0]
                                      or any(len(row) != len(self.cells[0]) for row in self.cells)):
            raise ValueError("A structured table needs a rectangular cell grid")
        if self.kind == "page" and (not self.asset or not self.reason):
            raise ValueError("A page fallback must retain the source image and the reason")
        return self


class Proposal(BaseModel):
    engine: str
    version: str
    kind: str
    source: SourceRef
    text: str = ""
    confidence: Annotated[float, Field(ge=0, le=1)] | None = None


class OmittedRegion(BaseModel):
    source: SourceRef
    reason: Literal["decorative_color_block", "decorative_icon", "background_replaced_by_text",
                    "blank_scan", "review_note_removed", "review_line_removed", "redundant_margin_number",
                    "outside_page_range"]


class PageStructure(BaseModel):
    # Rows contain left-to-right lanes, each with its blocks in reading order.
    rows: list[list[list[BlockId]]] | None = None
    row_overlap: Annotated[float, Field(ge=-1, le=1)] | None = None
    column_overlap: Annotated[float, Field(ge=-1, le=1)] | None = None
    column_continuation_gap: Annotated[float, Field(ge=0, le=1)] | None = None
    footer_region_start: Annotated[float, Field(ge=0, le=1)] | None = None
    page_references: list[BlockId] | None = None
    note_groups: list[list[BlockId]] = Field(default_factory=list)


class Page(BaseModel):
    number: PageNumber
    width: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    height: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    rotation: Literal[0, 90, 180, 270]
    blocks: list[Block]
    proposals: list[Proposal] = Field(default_factory=list)
    omissions: list[OmittedRegion] = Field(default_factory=list)
    excluded: bool = False
    style: str | None = None
    note_order: list[BlockId] = Field(default_factory=list)
    structure: PageStructure | None = None

    @model_validator(mode="after")
    def empty_page_requires_review(self):
        if self.outside_page_range:
            if self.blocks or self.proposals or not self.excluded:
                raise ValueError("An unselected page has no converted content")
        elif not self.blocks and not any(item.reason in {"review_line_removed", "blank_scan"} for item in self.omissions):
            raise ValueError("An empty page needs a recorded line deletion or blank scan")
        if self.structure is not None and self.structure.rows is not None:
            layout_ids = [identifier for row in self.structure.rows for lane in row for identifier in lane]
            if (any(not row or any(not lane for lane in row) for row in self.structure.rows)
                    or len(layout_ids) != len(self.blocks) or set(layout_ids) != {block.id for block in self.blocks}):
                raise ValueError("Page layout must include every block exactly once")
            if not set(self.structure.page_references or ()).issubset(layout_ids):
                raise ValueError("Page references must belong to the page layout")
        return self

    @property
    def outside_page_range(self):
        return any(item.reason == "outside_page_range" for item in self.omissions)

class OutlineEntry(BaseModel):
    title: str
    source: SourceRef
    level: Annotated[int, Field(ge=1)]
    target: BlockId | PageAnchor


class Book(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    revision: Digest
    parent_revision: Digest | None = None
    source_sha256: Digest
    title: str
    language: str
    rights: str
    source_page_count: PageNumber | None = None
    pages: Annotated[list[Page], Field(min_length=1)]
    outline: list[OutlineEntry] = Field(default_factory=list)

    @property
    def pdf_page_count(self) -> int:
        return self.source_page_count if self.source_page_count is not None else len(self.pages)

    def page_by_number(self, number: int) -> Page | None:
        return next((page for page in self.pages if page.number == number and not page.outside_page_range), None)

    def without_unselected_pages(self):
        pages = [page for page in self.pages if not page.outside_page_range]
        if len(pages) == len(self.pages):
            return self
        return Book.model_validate({**self.model_dump(exclude={"pages"}), "source_page_count": self.pdf_page_count,
                                    "pages": pages})

    @model_validator(mode="after")
    def consistent_sources(self):
        page_map = {page.number: page for page in self.pages}
        if list(page_map) != sorted(page_map) or len(page_map) != len(self.pages):
            raise ValueError("Original PDF page numbers must be unique and ordered")
        if self.pages[-1].number > self.pdf_page_count:
            raise ValueError("Original page number exceeds the PDF page count")
        if all(page.excluded for page in self.pages):
            raise ValueError("A book must retain at least one page")

        def check(source):
            page = page_map.get(source.page)
            if page is None or source.bbox[2] > page.width + 0.001 or source.bbox[3] > page.height + 0.001:
                raise ValueError("Source rectangle is outside the document")

        seen = set()
        for page in self.pages:
            if any(block.kind == "page" for block in page.blocks) and len(page.blocks) != 1:
                raise ValueError("A page fallback covers the whole page")
            figures = {block.id for block in page.blocks if block.kind in ("image", "vector", "table")}
            if any(block.caption_for and block.caption_for not in figures for block in page.blocks):
                raise ValueError("A caption must point to a figure on the same page")
            for block in page.blocks:
                if block.id in seen or block.sources[0].page != page.number:
                    raise ValueError("Invalid block ID or primary source")
                seen.add(block.id)
                for source in block.sources:
                    check(source)
            for proposal in page.proposals:
                if proposal.source.page != page.number:
                    raise ValueError("Proposal is attached to another page")
                check(proposal.source)
            for omission in page.omissions:
                if omission.source.page != page.number:
                    raise ValueError("Omitted region is attached to another page")
                check(omission.source)
        for entry in self.outline:
            check(entry.source)
            if entry.target not in seen and entry.target != f"page-{entry.source.page}":
                raise ValueError("Outline entry has an unknown target")
        return self
