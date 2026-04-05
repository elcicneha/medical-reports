# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Medical report PDF extraction pipeline. Parses lab report PDFs from 4 providers (Tata1mg, OrangeHealth, Redcliffe, Thyrocare) into structured JSON with metadata and test results.

## Commands

```bash
# Run extraction on PDFs (uses .venv)
.venv/bin/python extract.py samples/Tata1mg.pdf                  # prints JSON to stdout
.venv/bin/python extract.py samples/OrangeHealth.pdf -o out.json  # writes to file
.venv/bin/python extract.py samples/*.pdf -o results/             # one JSON per PDF in results/
```

No test framework, linter, or CI/CD is configured yet.

## Architecture

**Extraction pipeline** (`parsers/` package — PDF in, JSON out):
- `parsers/base.py` — `detect_provider()` (OCR-based, uses rapidocr on embedded images from first 3 pages), `BaseParser` abstract class, shared helpers (`parse_numeric`, `parse_ref_range`)
- Provider parsers: `tata1mg.py` (complete), `orange_health.py`, `redcliffe.py`, `thyrocare.py` (planned) — each subclasses `BaseParser`
- `extract.py` — CLI entry point, detects provider, dynamically loads the correct parser

**Library choice per provider** (documented in EXTRACTION_PLAN.md):
- Tata1mg → pdfplumber `extract_words()` (x-coordinate column bucketing)
- Redcliffe, Thyrocare → pdfplumber (raw text)
- OrangeHealth → pymupdf/fitz (block positions, x-coordinate splitting)

**Tata1mg parser design** (`parsers/tata1mg.py` — complete, all 31 tests verified):
- Uses `extract_words()` — each word has exact x0/y coordinates; words are bucketed into columns by x0 against column header boundaries
- Column header row (`Test Name Result Unit Bio. Method`) detected per page; its word x-positions seed the initial boundaries
- First data row calibrates bio/method boundaries (`_calibrate_from_data_row`) — header and data x-positions don't align exactly, but all continuation rows for a test do
- `_cluster_rows(words, y_tolerance=7)` — floor-division bucketing to handle sub-pixel y-offsets between words on the same row
- `_strip_page_footers(words)` — removes "Page X of Y" word sequences globally before processing
- End-of-section detection: stops parsing data on "Comment:", "Interpretation:", "This test has been performed", etc.
- Continuation rows (ref range spans multiple lines): bio-column words → `ref_parts`; method-column words → appended to `current["method"]` separately
- Test-name continuation (e.g. "Ultra Sensitive" wrapping to next line): detected by matching x0 of name-column word to last data row's name x0 (exact, < 1.0 tolerance) AND y-gap < 25 units

**`parse_ref_range()` in `base.py`** — dual strategy:
1. Colon-based label detection (`"Adult: 0.2-1.3"`) — requires a leading uppercase word + colon; sub-splits each value via `_split_by_ranges()` to catch merged entries; text before the first label preserved as `""` key
2. Range-pattern fallback (`_split_by_ranges`) — handles no-colon formats; merges compound ranges bridged by "and"/"to" (e.g. `"> 1 mg/L and < 3 mg/L"`)

**Provider detection design decisions:**
- Brand names are in logo images, not selectable text — OCR is required
- Images are listed from pages 1-3 upfront (free metadata read), then OCR'd one at a time with early exit
- Logo-sized images (<1500px) are prioritized over full-page backgrounds
- Redcliffe page 1 has an inline image (xref=0) that `get_images()` can't extract — page 2+ images work normally

**Planned full stack** (not started): FastAPI backend + Next.js frontend + PostgreSQL

## Output Schema

```json
{
  "metadata": { "provider", "patient_name", "age", "sex", "sample_collected" },
  "results": [{ "test_name", "value", "unit", "method", "reference_range" }]
}
```

`reference_range`: string for simple ranges, dict for categorized (e.g. `{"Adult": "0.2-1.3", "Neonate": "1.0-10.5"}`). `method` and `reference_range` are optional.

## Key Files

- `EXTRACTION_PLAN.md` — Detailed per-provider parsing strategy, skip rules, regex patterns, edge cases
- `GENERIC_EXTRACTION_PLAN.md` — Alternative universal token-classification approach
- `samples/` — 4 sample lab report PDFs (gitignored, test data)
- `debug/` — raw extraction debug output (words, layout, page dumps) — gitignored
- `research/` — `extract_compare.py` and its output (library comparison, historical reference)
