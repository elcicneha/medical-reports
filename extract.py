"""CLI entry point: detect provider and extract structured results from lab PDFs."""

import argparse
import json
import re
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


def _make_entry(file_stem: str, data: dict) -> dict:
    """Build a manifest entry from extracted data."""
    m = data.get("metadata", {})
    n_tests = len(data.get("results", []))
    provider = m.get("provider", "unknown").replace("_", " ").title()

    date_str = m.get("sample_collected", "")
    date_short = ""
    if date_str:
        match = re.search(r"([A-Za-z]{3,9})\s+(\d{4})", date_str)
        if match:
            date_short = f"{match.group(1)} {match.group(2)}"
        else:
            match = re.search(r"/([A-Za-z]{3,9})/(\d{4})", date_str)
            if match:
                date_short = f"{match.group(1)} {match.group(2)}"

    label = f"{provider} — {date_short}" if date_short else provider

    patient = m.get("patient_name", "")
    age = m.get("age")
    sex = (m.get("sex") or "")[:1]
    age_sex = f"{age}{sex}" if age else sex
    meta = f"{n_tests} tests"
    if patient:
        meta += f" · {patient}"
        if age_sex:
            meta += f", {age_sex}"

    return {"file": f"{file_stem}.json", "label": label, "meta": meta, "provider": m.get("provider", ""), "data": data}


def _write_reports_js(out_dir: Path, file_stem: str, data: dict) -> None:
    """Add or update reports.js — a JS file defining window.REPORTS.

    This lets viewer.html load all reports without a web server,
    since <script src="results/reports.js"> works on file:// URLs.
    """
    js_path = out_dir / "reports.js"

    # Load existing reports list
    reports = []
    if js_path.exists():
        try:
            src = js_path.read_text(encoding="utf-8")
            # Strip the wrapper to get the JSON array
            inner = re.search(r"window\.REPORTS\s*=\s*(\[.*\]);", src, re.DOTALL)
            if inner:
                reports = json.loads(inner.group(1))
        except Exception:
            pass

    entry = _make_entry(file_stem, data)
    # Replace existing entry for same file, or append
    reports = [r for r in reports if r.get("file") != entry["file"]]
    reports.append(entry)

    js = "window.REPORTS = " + json.dumps(reports, ensure_ascii=False) + ";"
    js_path.write_text(js, encoding="utf-8")
    print(f"updated {js_path}", file=sys.stderr)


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
                with open(out / f"{stem}.json", "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                print(f"wrote {out / stem}.json", file=sys.stderr)
                _write_reports_js(out, stem, data)
        else:
            with open(out, "w") as f:
                json.dump(results if len(results) > 1 else next(iter(results.values())), f, indent=2)
            print(f"wrote {out}", file=sys.stderr)
    else:
        json.dump(results if len(results) > 1 else next(iter(results.values())), sys.stdout, indent=2)
        print(file=sys.stdout)


if __name__ == "__main__":
    main()
