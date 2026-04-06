"""Thyrocare lab report parser — uses pdfplumber extract_text() with line-by-line parsing.

Each data page has a header 'TEST NAME TECHNOLOGY VALUE UNITS [Bio. Ref. Interval.]'.
The technology keyword is the column anchor — everything before it is the test name,
everything after is value + unit [+ inline ref range].

Three page layouts handled:
  A: single test; ref range in 'Bio. Ref. Interval.' block; 'Method:-' at bottom.
  B: multiple tests; ref range inline on data line; 'Method :' abbreviation table at bottom.
  C: multiple tests; each has its own 'Bio. Ref. Interval.' block and 'Method :' line.
"""

import re
from collections import defaultdict

import pdfplumber

from .base import BaseParser, parse_ref_range


# ---------------------------------------------------------------------------
# Page classification
# ---------------------------------------------------------------------------

_SKIP_PAGE_MARKERS = (
    "report availability summary",
    "tests outside reference range",
    "report status : complete report",
    "conditions of reporting",
)

# Matches both 'TECHNOLOGY' and 'METHODOLOGY' column header variants
_COLUMN_HEADER_RE = re.compile(
    r"TEST\s+NAME\s+(?:TECHNOLOGY|METHODOLOGY)\s+VALUE\s+UNITS",
    re.IGNORECASE,
)


def _is_data_page(text: str) -> bool:
    lower = text.lower()
    if any(m in lower for m in _SKIP_PAGE_MARKERS):
        return False
    return bool(_COLUMN_HEADER_RE.search(text))


# ---------------------------------------------------------------------------
# Data line detection via technology keyword anchor
# ---------------------------------------------------------------------------

_TECHNOLOGIES = [
    "SLS-Hemoglobin Method",
    "CPH Detection",
    "I.S.E - INDIRECT",
    "IMMUNOTURBIDIMETRY",
    "HF & EI",
    "HF & FC",
    "Flow Cytometry",
    "LC-MS/MS",
    "ICP-MS",
    "C.L.I.A",
    "E.C.L.I.A",
    "E.L.I.S.A",
    "C.M.I.A",
    "H.P.L.C",
    "PHOTOMETRY",
    "CALCULATED",
]

_TECH_ALT = "|".join(
    re.escape(t) for t in sorted(_TECHNOLOGIES, key=len, reverse=True)
)

# Groups: 1=test_name, 2=technology, 3=value (may carry '<' prefix), 4=units[+ref]
_DATA_RE = re.compile(
    rf"^(.+?)\s+({_TECH_ALT})\s+([<>]?\s*\d[\d.]*)\s+(.+)$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Bio. Ref. Interval. block — end-of-block conditions
# ---------------------------------------------------------------------------

_BIO_REF_END_LOWER = (
    "clinical significance",
    "clinical reference",
    "kit validation",
    "method",
    "please correlate",
    "specifications",
    "disclaimer",
    "*note",
    "note :",
    "pregnancy reference",
    "comments :",
    "tests done",
    "report remarks",
    "references :",
    "high values",
    "alert",
    "dr ",
    "page :",
    "~~ end",
)


def _ends_bio_ref(line: str) -> bool:
    low = line.lower()
    return any(low.startswith(p) for p in _BIO_REF_END_LOWER)


# ---------------------------------------------------------------------------
# Inline ref splitting (Layout B)
# ---------------------------------------------------------------------------

_X10_UNIT_RE = re.compile(r"^(X\s+10\S+(?:\s*/\s*\S+)?)\s+(.+)$")


def _split_units_ref(units_rest: str) -> tuple[str, str | None]:
    """Split 'units [ref_range]' into (unit, ref_or_none).

    Handles 'X 10^6/µL 3.8-4.8' and 'X 10³ / µL 4.0 - 10.0' as multi-word units.
    Refs starting with '*' (e.g. '*Refer Note below') are treated as absent.
    """
    m = _X10_UNIT_RE.match(units_rest)
    if m:
        ref = m.group(2).strip()
        return m.group(1).strip(), (None if ref.startswith("*") else ref)
    parts = units_rest.split(None, 1)
    if len(parts) == 1:
        return parts[0], None
    ref = parts[1].strip()
    return parts[0], (None if ref.startswith("*") else ref)


# ---------------------------------------------------------------------------
# Ref range table parsing (Bio. Ref. Interval. block)
# ---------------------------------------------------------------------------

# Detects numeric ranges and comparators, including "> = 90" spaced variants
_RANGE_ATOM_RE = re.compile(
    r"[<>≤≥]\s*=?\s*[\d.]+(?:\s*[-–]\s*[\d.]+)?"  # comparator: "> = 90", "< 200"
    r"|[\d.]+\s*[-–]\s*[\d.]+"                       # range: "60 - 89", "18-21"
)


def _parse_ref_line(line: str) -> tuple[str, str | None]:
    """Extract (label, value) from a single ref range line.

    Handles:
    - 'LABEL : VALUE'     → (label, value)
    - 'RANGE : LABEL'     → (label, range)  e.g. eGFR "> = 90 : Normal"
    - 'LABEL VALUE'       → last range token is value, rest is label
    - pure text / no value → (line, None)
    """
    colon_m = re.match(r"^(.+?)\s*:\s*(.+)$", line)
    if colon_m:
        left = colon_m.group(1).strip()
        right = colon_m.group(2).strip()
        left_has_range = bool(_RANGE_ATOM_RE.search(left))
        right_has_range = bool(_RANGE_ATOM_RE.search(right))
        # Inverted "RANGE : LABEL" → normalise to label:range
        if left_has_range and not right_has_range:
            return right, left
        return left, right

    # No colon: last range token = value, everything before it (+ trailing unit) = label
    ranges = list(_RANGE_ATOM_RE.finditer(line))
    if not ranges:
        return line.strip(), None
    last = ranges[-1]
    label = line[: last.start()].strip()
    tail = line[last.end() :].strip()
    # RANGE - LABEL format (e.g. "1.00 - 3.00 - Average Risk", "< 1.00 - Low Risk")
    if not label and tail.startswith("- ") and re.search(r"[A-Za-z]", tail[2:]):
        return tail[2:].strip(), last.group()
    value = f"{last.group()} {tail}".strip() if tail else last.group()
    return label, value


def _cluster_words_by_y(words: list[dict], tol: int = 5) -> list[list[dict]]:
    """Group words into rows using floor-division y-bucketing."""
    buckets: dict[int, list[dict]] = defaultdict(list)
    for w in words:
        key = int(w["top"] / tol) * tol
        buckets[key].append(w)
    return [buckets[k] for k in sorted(buckets)]


def _extract_ref_table_from_words(page, n_cols: int) -> dict | None:
    """Extract a multi-column borderless ref table using word x-positions.

    Finds the Bio. Ref. Interval. section on the page, clusters words into rows,
    then uses the midpoints between the largest x-gaps in the header row to define
    column boundaries. Returns a flat dict keyed as '{row_label} {col_header}'.
    """
    try:
        words = page.extract_words()
    except Exception:
        return None
    if not words:
        return None

    # Locate the Bio. Ref. Interval. line by word sequence
    bio_y = None
    for i, w in enumerate(words):
        if (
            w["text"] == "Bio."
            and i + 2 < len(words)
            and words[i + 1]["text"] == "Ref."
            and words[i + 2]["text"] == "Interval."
        ):
            bio_y = w["top"]
            break
    if bio_y is None:
        return None

    # End of section: first 'Clinical' / 'Method' / 'Please' word below bio_y
    end_y = float("inf")
    for w in words:
        if w["top"] > bio_y and w["text"].lower() in ("clinical", "method", "please"):
            end_y = w["top"]
            break

    # Words strictly between the Bio. Ref. Interval. header line and end marker
    section = [w for w in words if w["top"] > bio_y + 2 and w["top"] < end_y]
    if not section:
        return None

    rows = _cluster_words_by_y(section)
    if len(rows) < 2:
        return None

    # Derive column boundaries from the header row (row 0) using midpoints
    # between the n_cols-1 largest x-gaps
    header_xs = sorted({w["x0"] for w in rows[0]})
    if len(header_xs) < n_cols:
        return None

    gaps = sorted(
        [(header_xs[i + 1] - header_xs[i], i) for i in range(len(header_xs) - 1)],
        reverse=True,
    )
    # Midpoints of the largest gaps become column boundaries
    boundaries = sorted(
        (header_xs[g[1]] + header_xs[g[1] + 1]) / 2 for g in gaps[: n_cols - 1]
    )
    col_starts = [0.0] + boundaries

    def col_of(x: float) -> int:
        for c in range(len(col_starts) - 1, -1, -1):
            if x >= col_starts[c]:
                return c
        return 0

    # Build column names from header row
    col_names = [""] * n_cols
    for w in rows[0]:
        c = col_of(w["x0"])
        col_names[c] = (col_names[c] + " " + w["text"]).strip()
    if not all(col_names):
        return None

    # Build result from data rows
    result: dict = {}
    for row in rows[1:]:
        cols = [""] * n_cols
        for w in row:
            c = col_of(w["x0"])
            cols[c] = (cols[c] + " " + w["text"]).strip()
        if not cols[0]:
            continue
        row_key = cols[0]
        for ci, col_header in enumerate(col_names[1:], start=1):
            if ci < len(cols) and cols[ci]:
                result[f"{row_key} {col_header}".strip()] = cols[ci]

    return result if len(result) >= 2 else None


def _extract_colon_pair_table_from_words(page, n_cols: int = 2) -> dict | None:
    """Extract a multi-column table where each cell is a 'LABEL: VALUE' pair.

    Used when the Bio. Ref. Interval. block has two independent columns of
    'LABEL: VALUE' entries side by side (e.g. HbA1c ADA guidelines table).
    Column boundary is derived from the largest x-gap in the header row.
    Each column's text is parsed independently via _parse_ref_line().
    """
    try:
        words = page.extract_words()
    except Exception:
        return None
    if not words:
        return None

    # Locate Bio. Ref. Interval. line
    bio_y = None
    for i, w in enumerate(words):
        if (
            w["text"] == "Bio."
            and i + 2 < len(words)
            and words[i + 1]["text"] == "Ref."
            and words[i + 2]["text"] == "Interval."
        ):
            bio_y = w["top"]
            break
    if bio_y is None:
        return None

    end_y = float("inf")
    for w in words:
        if w["top"] > bio_y and w["text"].lower() in ("clinical", "method", "please"):
            end_y = w["top"]
            break

    section = [w for w in words if w["top"] > bio_y + 2 and w["top"] < end_y]
    if not section:
        return None

    rows = _cluster_words_by_y(section)
    if len(rows) < 2:
        return None

    # Derive column boundary from the largest x-gap in the header row (row 0)
    header_xs = sorted({w["x0"] for w in rows[0]})
    if len(header_xs) < n_cols:
        return None

    gaps = sorted(
        [(header_xs[i + 1] - header_xs[i], i) for i in range(len(header_xs) - 1)],
        reverse=True,
    )
    boundaries = sorted(
        (header_xs[g[1]] + header_xs[g[1] + 1]) / 2 for g in gaps[: n_cols - 1]
    )
    col_starts = [0.0] + boundaries

    def col_of(x: float) -> int:
        for c in range(len(col_starts) - 1, -1, -1):
            if x >= col_starts[c]:
                return c
        return 0

    # Parse each row: split words into columns, run _parse_ref_line on each cell
    result: dict = {}
    for row in rows:
        cols = [""] * n_cols
        for w in row:
            c = col_of(w["x0"])
            cols[c] = (cols[c] + " " + w["text"]).strip()
        for col_text in cols:
            if not col_text:
                continue
            label, value = _parse_ref_line(col_text)
            if label and value is not None:
                result[label] = value

    return result if len(result) >= 2 else None


def _parse_ref_table(ref_parts: list[str], page=None) -> str | dict:
    """Parse collected Bio. Ref. Interval. lines into a string or structured dict.

    Strategy (in order):
    1. Single meaningful line → fall back to parse_ref_range() unchanged.
    2. Lines with 3+ range tokens → multi-column numeric table → word-position extraction.
    3. Multiple digit lines each with 2+ colons → two-column LABEL:VALUE table → word-position extraction.
    4. Multi-line → per-line parsing with section context and RANGE:LABEL inversion.
    """
    lines = [l.strip() for l in ref_parts if l.strip()]
    if not lines:
        return ""

    # '||' separates two label:value pairs on one line — expand into separate lines
    if any("||" in l for l in lines):
        expanded = []
        for l in lines:
            expanded.extend(part.strip() for part in l.split("||"))
        lines = [l for l in expanded if l]

    digit_lines = [l for l in lines if re.search(r"\d", l)]

    # Single meaningful line: use existing parse_ref_range unchanged
    if len(digit_lines) <= 1:
        return parse_ref_range(" ".join(lines))

    # Multi-column table detection (e.g. DHEA: "18 - 21  51 - 321  24 - 537")
    max_ranges = max(len(list(_RANGE_ATOM_RE.finditer(l))) for l in digit_lines)
    if max_ranges >= 3:
        if page is not None:
            table = _extract_ref_table_from_words(page, max_ranges)
            if table:
                return table
        # pdfplumber found nothing (borderless / unusual layout) — store raw
        return " ".join(lines)

    # Two-column LABEL:VALUE table detection (e.g. HbA1c: merged two-column ADA table).
    # Signal: multiple digit lines where at least one has 2+ colons, indicating
    # two independent "LABEL: VALUE" columns got merged by extract_text().
    max_colon_count = max(l.count(":") for l in digit_lines)
    if len(digit_lines) >= 2 and max_colon_count >= 2:
        if page is not None:
            table = _extract_colon_pair_table_from_words(page, n_cols=2)
            if table:
                return table
        return " ".join(lines)

    # Per-line parsing
    result: dict = {}
    section = ""
    for line in lines:
        if not re.search(r"\d", line):
            # Short demographic labels ("Male", "Female") become section context.
            # Multi-word column headers ("Age Reference range", "Age") are dropped.
            is_demographic = (
                len(line.split()) <= 2
                and not re.search(r"\b(age|reference|range|years?|interval)\b", line, re.I)
            )
            if is_demographic:
                section = line
            continue
        label, value = _parse_ref_line(line)
        if value is None:
            continue
        full_label = (
            f"{section} {label}".strip() if (section and label) else (label or section or "")
        )
        if full_label:
            result[full_label] = value

    if len(result) >= 2:
        return result
    if len(result) == 1:
        return next(iter(result.values()))
    return parse_ref_range(" ".join(lines))


# ---------------------------------------------------------------------------
# Flush helper
# ---------------------------------------------------------------------------

def _flush(
    current: dict | None, ref_parts: list[str], results: list[dict], page=None
) -> None:
    if current is None:
        return
    if ref_parts:
        ref = _parse_ref_table(ref_parts, page)
        if ref:
            current["reference_range"] = ref
    if not current.get("method"):
        current.pop("method", None)
    if not current.get("technology"):
        current.pop("technology", None)
    if not current.get("unit"):
        current.pop("unit", None)
    results.append(current)


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

def _parse_metadata(lines: list[str]) -> dict:
    """Extract patient info from page header lines.

    Two known formats:
    - Old: 'Patient Name : NEHA GUPTA(25Y/F)  Sample Collected on (SCT): 16 Dec 2025 07:53'
    - New: 'NAME : RISHIKESH RANJAN (28Y/M)' with 'Sample Collected on (SCT) :03 Jun 2025 15:50' in footer
    """
    meta: dict = {"provider": "thyrocare"}
    for line in lines:
        if "patient_name" not in meta:
            m = re.search(r"(?:Patient\s+)?Name\s*:\s*(.+?)\s*\((\d+)Y/([MF])\)", line, re.IGNORECASE)
            if m:
                meta["patient_name"] = m.group(1).strip().title()
                meta["age"] = int(m.group(2))
                meta["sex"] = "Male" if m.group(3).upper() == "M" else "Female"
        if "sample_collected" not in meta and "Sample Collected on (SCT)" in line:
            m = re.search(
                r"Sample Collected on \(SCT\)\s*:\s*(.+?)(?:\s+Sample Received|$)", line
            )
            if m:
                meta["sample_collected"] = m.group(1).strip()
    return meta


# ---------------------------------------------------------------------------
# Per-page result parser
# ---------------------------------------------------------------------------

def _parse_page(lines: list[str], page=None) -> list[dict]:
    results: list[dict] = []
    current: dict | None = None
    ref_parts: list[str] = []
    past_header = False
    inline_ref = False
    in_bio_ref = False

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        if not past_header:
            if _COLUMN_HEADER_RE.search(line):
                past_header = True
                inline_ref = bool(
                    re.search(r"Bio\.\s*Ref\.\s*Interval", line, re.IGNORECASE)
                )
            continue

        # Data line check first — a new test in Layout C correctly terminates
        # any open bio-ref block before starting the new test
        m = _DATA_RE.match(line)
        if m:
            _flush(current, ref_parts, results, page)
            technology = m.group(2).strip()
            units_rest = m.group(4).strip()

            if inline_ref:
                unit, ref = _split_units_ref(units_rest)
            else:
                unit = units_rest
                ref = None

            current = {
                "test_name": m.group(1).strip(),
                "value": m.group(3).strip(),
                "unit": unit,
                "technology": technology,
                "method": None,
            }
            ref_parts = [ref] if ref else []
            in_bio_ref = False
            continue

        if line.startswith("Bio. Ref. Interval."):
            in_bio_ref = True
            continue

        if in_bio_ref:
            if _ends_bio_ref(line):
                in_bio_ref = False
                # fall through: method lines must still be processed below
            else:
                ref_parts.append(line)
                continue

        # Method line: 'Method:- TEXT' or 'Method : TEXT'
        mm = re.match(r"^Method\s*:[-\s]*(.*)", line, re.IGNORECASE)
        if mm:
            method_text = mm.group(1).strip()
            if method_text and current is not None:
                current["method"] = method_text
            continue

        # Everything else (prose, footers, section dividers, abbreviation tables) — skip

    _flush(current, ref_parts, results, page)
    return results


# ---------------------------------------------------------------------------
# Parser class
# ---------------------------------------------------------------------------

class ThyrocareParser(BaseParser):
    def parse(self, pdf_path: str) -> dict:
        metadata: dict = {}
        results: list[dict] = []
        metadata_extracted = False

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if not text:
                    continue
                if not _is_data_page(text):
                    continue

                lines = text.splitlines()

                if not metadata_extracted:
                    metadata = _parse_metadata(lines)
                    metadata_extracted = True

                results.extend(_parse_page(lines, page))

        return {"metadata": metadata, "results": results}
