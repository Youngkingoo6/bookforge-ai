"""Validated BookIR contract for source-bound conversion."""

from math import isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator


Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Region = tuple[float, float, float, float]
PageNumber = Annotated[int, Field(ge=1)]
Media = Literal["image/png", "image/jpeg", "image/svg+xml"]
BlockId = Annotated[str, StringConstraints(pattern=r"^p[1-9][0-9]*-[1-9][0-9]*$")]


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

    @model_validator(mode="after")
    def valid_representation(self):
        if sum(value is not None for value in (self.text, self.cells, self.asset)) != 1:
            raise ValueError("A block needs exactly one export representation")
        if self.asset and self.asset.source not in self.sources:
            raise ValueError("Asset source is missing from its block")
        if self.text is not None and (self.kind not in ("text", "heading") or not self.text.strip()):
            raise ValueError("Text representation needs a text or heading block")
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


class Page(BaseModel):
    number: PageNumber
    width: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    height: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    rotation: Literal[0, 90, 180, 270]
    blocks: Annotated[list[Block], Field(min_length=1)]
    proposals: list[Proposal] = Field(default_factory=list)


class OutlineEntry(BaseModel):
    title: str
    source: SourceRef
    level: Annotated[int, Field(ge=1)]
    target: BlockId


class Book(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    revision: Digest
    parent_revision: Digest | None = None
    source_sha256: Digest
    title: str
    language: str
    rights: str
    pages: Annotated[list[Page], Field(min_length=1)]
    outline: list[OutlineEntry] = Field(default_factory=list)

    @model_validator(mode="after")
    def consistent_sources(self):
        page_map = {page.number: page for page in self.pages}
        if list(page_map) != list(range(1, len(self.pages) + 1)) or len(page_map) != len(self.pages):
            raise ValueError("Pages must be contiguous and ordered")

        def check(source):
            page = page_map.get(source.page)
            if page is None or source.bbox[2] > page.width + 0.001 or source.bbox[3] > page.height + 0.001:
                raise ValueError("Source rectangle is outside the document")

        seen = set()
        for page in self.pages:
            if any(block.kind == "page" for block in page.blocks) and len(page.blocks) != 1:
                raise ValueError("A page fallback covers the whole page")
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
        for entry in self.outline:
            check(entry.source)
            if entry.target not in seen:
                raise ValueError("Outline entry has an unknown target")
        return self
