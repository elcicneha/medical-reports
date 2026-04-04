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
- Provider parsers (planned): `tata1mg.py`, `orange_health.py`, `redcliffe.py`, `thyrocare.py` — each subclasses `BaseParser`
- `extract.py` — CLI entry point, detects provider, dynamically loads the correct parser

**Library choice per provider** (documented in EXTRACTION_PLAN.md):
- Tata1mg, Redcliffe, Thyrocare → pdfplumber (raw text)
- OrangeHealth → pymupdf/fitz (block positions, x-coordinate splitting)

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
- `research/` — `extract_compare.py` and its output (library comparison, historical reference)
