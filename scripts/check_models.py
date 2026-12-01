"""Summarize fixture agreement in Marker and MinerU model outputs."""

import argparse
from collections import Counter
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
from zipfile import ZipFile


class TableReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.cell = None
        self.merged = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        if tag in {"td", "th"}:
            self.cell = []
            self.merged |= any(key in {"rowspan", "colspan"} and val != "1" for key, val in attrs)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.rows and self.cell is not None:
            self.rows[-1].append("".join(self.cell).strip())
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)


def result(pages, truth):
    worksheet = pages[truth["worksheet_page"] - 1]
    scan = pages[truth["scan_page"] - 1]
    paragraphs = [region["expected"] for region in truth["worksheet"] if region["kind"] in {"section", "text"}]
    expected_table = next(region["expected"] for region in truth["worksheet"]
                          if region["kind"] == "table" and "expected" in region)
    expected_formula = next(region["latex"] for region in truth["worksheet"] if region["kind"] == "formula")
    worksheet_content = " ".join(block["content"] for block in worksheet)
    scan_content = " ".join(block["content"] for block in scan)
    table_rows, merged_headers = [], []
    for block in worksheet:
        content = block["content"]
        if "<table" in content:
            reader = TableReader()
            reader.feed(content)
            table_rows.append(reader.rows)
            if reader.merged and reader.rows:
                merged_headers.append(reader.rows[0])
        elif block["type"] == "table" and content.startswith("|"):
            rows = [[cell.strip() for cell in line.strip("|").split("|")]
                    for line in content.splitlines()]
            table_rows.append([rows[0], *rows[2:]])
    formulas = [block["content"] for block in worksheet
                if block["type"].lower() in {"equation", "interline_equation", "formula"}
                or "v =" in block["content"]]
    return {
        "pages": len(pages),
        "all_block_types": dict(Counter(block["type"] for page in pages for block in page)),
        "worksheet_block_types": dict(Counter(block["type"] for block in worksheet)),
        "worksheet_image_regions": [block["bbox"] for block in worksheet
                                    if block["type"].lower() in {"image", "figure", "picture"}],
        "worksheet_text_found_exact": sum(value in worksheet_content for value in paragraphs),
        "worksheet_text_expected": len(paragraphs),
        "scan_text_found_exact": sum(value in scan_content for value in truth["scan_expected"]),
        "scan_text_expected": len(truth["scan_expected"]),
        "simple_table_cells_exact": sum(map(len, expected_table))
        if expected_table in table_rows else 0,
        "merged_table_header_retained": ["Average over repeated trials"] in merged_headers,
        "worksheet_formula_matches": any("".join(item.split()) == "".join(expected_formula.split())
                                         for item in formulas),
        "worksheet_formula_candidates": formulas,
    }


def marker_output(path):
    pages = json.loads(path.read_text(encoding="utf-8"))["children"]
    return [[{"type": block["block_type"], "content": block.get("html") or "", "bbox": block["bbox"]}
             for block in page.get("children") or []] for page in pages]


def mineru_output(path):
    with ZipFile(path) as archive:
        structured = json.loads(archive.read("structured_content.json"))
    return [[{"type": block["type"], "content": block.get("content") or "", "bbox": block["bbox"]}
             for block in page["blocks"]] for page in structured["pages"]]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mineru", type=Path, default=Path(".cache/mineru-result.zip"))
    args = cli.parse_args()
    truth = json.loads(Path("output/ground-truth.json").read_text(encoding="utf-8"))
    marker = Path(".cache/marker-result/benchmark/benchmark.json")
    report = {"marker": result(marker_output(marker), truth),
              "mineru": result(mineru_output(args.mineru), truth)}
    report["marker"]["raw_output_sha256"] = sha256(marker.read_bytes()).hexdigest()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
