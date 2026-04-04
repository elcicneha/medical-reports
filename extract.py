"""CLI entry point: detect provider and extract structured results from lab PDFs."""

import argparse
import json
import sys
from pathlib import Path

from parsers import detect_provider

# Parser classes to be implemented in later phases
PARSERS: dict[str, str] = {
    "tata1mg": "parsers.tata1mg.Tata1mgParser",
    "orange_health": "parsers.orange_health.OrangeHealthParser",
    "redcliffe": "parsers.redcliffe.RedcliffeParser",
    "thyrocare": "parsers.thyrocare.ThyrocareParser",
}


def _load_parser(provider: str):
    """Dynamically import and return the parser class for a provider."""
    if provider not in PARSERS:
        return None
    module_path, class_name = PARSERS[provider].rsplit(".", 1)
    import importlib
    module = importlib.import_module(module_path)
    return getattr(module, class_name)()


def process_pdf(pdf_path: str) -> dict | None:
    """Detect provider and parse a single PDF. Returns result dict or None."""
    provider = detect_provider(pdf_path)
    print(f"{pdf_path}: detected provider = {provider}", file=sys.stderr)

    if provider == "undefined":
        print(f"{pdf_path}: unknown provider, skipping", file=sys.stderr)
        return None

    try:
        parser = _load_parser(provider)
    except (ImportError, AttributeError):
        print(f"{pdf_path}: parser for '{provider}' not yet implemented", file=sys.stderr)
        return None

    return parser.parse(pdf_path)


def main():
    ap = argparse.ArgumentParser(description="Extract structured results from lab report PDFs")
    ap.add_argument("pdfs", nargs="+", help="PDF file path(s)")
    ap.add_argument("-o", "--output", help="Output file or directory")
    args = ap.parse_args()

    results = {}
    for pdf in args.pdfs:
        path = Path(pdf)
        if not path.exists():
            print(f"SKIP (not found): {pdf}", file=sys.stderr)
            continue
        result = process_pdf(str(path))
        if result is not None:
            results[path.stem] = result

    if not results:
        sys.exit(0)

    # Output
    if args.output:
        out = Path(args.output)
        if out.is_dir() or args.output.endswith("/"):
            out.mkdir(parents=True, exist_ok=True)
            for stem, data in results.items():
                with open(out / f"{stem}.json", "w") as f:
                    json.dump(data, f, indent=2)
                print(f"wrote {out / stem}.json", file=sys.stderr)
        else:
            with open(out, "w") as f:
                json.dump(results if len(results) > 1 else next(iter(results.values())), f, indent=2)
            print(f"wrote {out}", file=sys.stderr)
    else:
        json.dump(results if len(results) > 1 else next(iter(results.values())), sys.stdout, indent=2)
        print(file=sys.stdout)


if __name__ == "__main__":
    main()
