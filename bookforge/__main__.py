"""Convert a lawful PDF into an independently verifiable local book."""

import argparse
import json
from pathlib import Path

from .adapters import ENGINES
from .convert import export, prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--rights", required=True, help="Why this PDF can be lawfully processed")
    parser.add_argument("--title")
    parser.add_argument("--language", default="en")
    parser.add_argument("--epubcheck", required=True, type=Path, help="Path to the EPUBCheck JAR")
    parser.add_argument("--kindle", action="store_true", help="Also produce an AZW3 for USB import")
    parser.add_argument("--structured-tables", action="store_true",
                        help="Use verified editable tables for historical benchmark reproduction")
    for engine in ENGINES:
        parser.add_argument(f"--{engine}", type=Path, help=f"Local {engine} output with source regions")
    args = parser.parse_args()
    if not args.rights.strip():
        parser.error("--rights requires a non-empty declaration")
    sidecars = [(engine, getattr(args, engine)) for engine in ENGINES if getattr(args, engine)]
    book = prepare(args.pdf, args.workspace, rights=args.rights, language=args.language,
                   title=args.title, adapters=sidecars, preserve_table_images=not args.structured_tables)
    destination = export(args.workspace, book.revision, args.epubcheck, kindle=args.kindle)
    print(json.dumps({"revision": book.revision, "export": str(destination)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
