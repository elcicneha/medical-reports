# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Medical report PDF extraction pipeline. Parses lab report PDFs from 4 providers (Tata1mg, OrangeHealth, Redcliffe, Thyrocare) into structured JSON with metadata and test results. Includes a standalone HTML viewer (`viewer.html`).

## Commands

```bash
# Extract a PDF — prints JSON to stdout
.venv/bin/python extract.py samples/Tata1mg.pdf

# Extract and write to results/ (also updates results/reports.js for the viewer)
.venv/bin/python extract.py samples/Thyrocare.pdf -o results/

# Extract multiple PDFs at once
.venv/bin/python extract.py samples/*.pdf -o results/

# Open the viewer (no server needed — just open the file)
open viewer.html
```

No test framework, linter, or CI/CD is configured yet.

## Architecture

**Extraction pipeline** (`parsers/` package — PDF in, JSON out):
- `parsers/base.py` — `detect_provider()` (OCR-based, uses rapidocr on embedded images from first 3 pages), `BaseParser` abstract class, shared helpers (`parse_numeric`, `parse_ref_range`)
- Provider parsers: `tata1mg.py` ✅, `thyrocare.py` ✅, `orange_health.py` (planned), `redcliffe.py` (planned) — each subclasses `BaseParser`
- `extract.py` — CLI entry point; detects provider, routes to parser, writes JSON; when `-o <dir>` is used also maintains `results/reports.js` for the viewer

**Library choice per provider** (documented in EXTRACTION_PLAN.md):
- Tata1mg → pdfplumber `extract_words()` (x-coordinate column bucketing)
- Thyrocare → pdfplumber `extract_text()` (line-by-line with technology keyword anchor)
- Redcliffe → pdfplumber raw text (planned)
- OrangeHealth → pymupdf/fitz block positions (planned)

**Viewer** (`viewer.html`):
- Standalone HTML file, no server required — open directly in browser
- Loads report data from `results/reports.js` (a `<script>` tag defining `window.REPORTS`)
- `results/reports.js` is auto-generated/updated by `extract.py -o results/`
- Also supports drag-and-drop or paste of a JSON file for one-off viewing

---

## Tata1mg parser (`parsers/tata1mg.py` — complete, all 31 tests verified)

- Uses `extract_words()` — each word has exact x0/y coordinates; words are bucketed into columns by x0 against column header boundaries
- Column header row (`Test Name Result Unit Bio. Method`) detected per page; its word x-positions seed the initial boundaries
- First data row calibrates bio/method boundaries (`_calibrate_from_data_row`) — header and data x-positions don't align exactly, but all continuation rows for a test do
- `_cluster_rows(words, y_tolerance=7)` — floor-division bucketing to handle sub-pixel y-offsets between words on the same row
- `_strip_page_footers(words)` — removes "Page X of Y" word sequences globally before processing
- End-of-section detection: stops parsing data on "Comment:", "Interpretation:", "This test has been performed", etc.
- Continuation rows (ref range spans multiple lines): bio-column words → `ref_parts`; method-column words → appended to `current["method"]` separately
- Test-name continuation (e.g. "Ultra Sensitive" wrapping to next line): detected by matching x0 of name-column word to last data row's name x0 (exact, < 1.0 tolerance) AND y-gap < 25 units

---

## Thyrocare parser (`parsers/thyrocare.py` — complete, all 108 tests verified)

**Page classification:** Pages with `Report Availability Summary`, `Tests Outside Reference Range`, `Report Status : Complete Report`, or `Conditions of Reporting` are skipped. Data pages contain `TEST NAME TECHNOLOGY VALUE UNITS` (or `METHODOLOGY` variant).

**Data line detection:** The technology keyword (e.g. `LC-MS/MS`, `PHOTOMETRY`, `E.C.L.I.A`) acts as a column anchor. `_DATA_RE` regex captures `test_name`, `technology`, `value`, `units[+ref]` from each data line.

**Three page layouts:**
- **Layout A** — single test; ref range in a `Bio. Ref. Interval.` block below; `Method:-` at bottom
- **Layout B** — multiple tests; ref range inline in the `Bio. Ref. Interval.` column on the data line
- **Layout C** — multiple tests (e.g. Apolipoprotein page); each test has its own `Bio. Ref. Interval.` block and `Method :` line

**Ref range parsing** (`_parse_ref_table`), in priority order:
1. Single digit line → `parse_ref_range()` unchanged
2. 3+ range atoms per line → borderless multi-column numeric table (e.g. DHEA 14-entry grid) → `_extract_ref_table_from_words()` using word x-positions and header-row gap detection
3. Multiple digit lines with 2+ colons per line → two-column LABEL:VALUE table (e.g. HbA1c ADA guidelines) → `_extract_colon_pair_table_from_words()`, same gap-detection approach but parses each cell via `_parse_ref_line()`
4. Multi-line → per-line parsing via `_parse_ref_line()` with section context (pure-text lines ≤2 words become label prefixes, e.g. "Male"/"Female")

**`_parse_ref_line()` handles:**
- `LABEL : VALUE` → `(label, value)` — standard
- `RANGE : LABEL` → inverted to `(label, range)` when left side has a range atom and right doesn't (e.g. eGFR `"> = 90 : Normal"`)
- `RANGE - LABEL` → `(label, range)` when no colon and tail starts with `"- "` + alphabetic text (e.g. HS-CRP `"< 1.00 - Low Risk"`)

---

## `parse_ref_range()` in `base.py` — dual strategy:
1. Colon-based label detection (`"Adult: 0.2-1.3"`) — requires a leading uppercase word + colon; sub-splits each value via `_split_by_ranges()` to catch merged entries; text before the first label preserved as `""` key
2. Range-pattern fallback (`_split_by_ranges`) — handles no-colon formats; merges compound ranges bridged by "and"/"to" (e.g. `"> 1 mg/L and < 3 mg/L"`)

## Provider detection design decisions:
- Brand names are in logo images, not selectable text — OCR is required
- Images are listed from pages 1-3 upfront (free metadata read), then OCR'd one at a time with early exit
- Logo-sized images (<1500px) are prioritized over full-page backgrounds
- Redcliffe page 1 has an inline image (xref=0) that `get_images()` can't extract — page 2+ images work normally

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
- `samples/` — 5 sample PDFs: Tata1mg.pdf, Tata1mg2.pdf, Thyrocare.pdf, OrangeHealth.pdf, Redcliffe.pdf (gitignored)
- `results/` — extracted JSONs + `reports.js` (loaded by viewer) — gitignored
- `debug/` — raw extraction debug output (gitignored)
- `research/` — `extract_compare.py` and its output (library comparison, historical reference)

**Planned full stack** (not started): FastAPI backend + Next.js frontend + PostgreSQL
