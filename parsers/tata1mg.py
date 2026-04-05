"""Tata1mg lab report parser — uses pdfplumber extract_words() for column assignment.

Column assignment is derived from the x-coordinates of the column header words
("Test Name", "Result", "Unit", "Bio.", "Method") found on each page. Words in
each data row are then bucketed into columns by their x0 position.

Continuation rows (wrapped ref-range text) have no words in the Test/Result/Unit
columns and are appended to the previous test's ref_range.
"""

import re
from collections import defaultdict

import pdfplumber

from .base import BaseParser, parse_numeric, parse_ref_range

# Patterns that mark commentary / footer text we skip even if they end up in the
# test-name column due to page layout
# Lines that signal the end of the data section on a page.
# When any name-column word starts with one of these, we stop parsing data.
_END_SECTION_LOWER = (
    "comment",
    "interpretation",
    "this test has been performed",
    "please note",
    "factors that",
    "note:",
    "adapted from",
    "•",
    "*",
)

# Lines to silently skip (but don't stop the section)
_SKIP_LOWER_PREFIXES = (
    "address:",
    "page ",
)

# Ref-range zones that start with a category label
_REF_LABEL_RE = re.compile(
    r"^([A-Z][A-Za-z\s()/]+?)\s*:?\s*([\d.<>≤≥\-–/,]+.*)$"
)


def _is_end_section(text: str) -> bool:
    low = text.lower()
    return any(low.startswith(p) for p in _END_SECTION_LOWER)


def _is_skip(text: str) -> bool:
    low = text.lower()
    return any(low.startswith(p) for p in _SKIP_LOWER_PREFIXES)


_PAGE_FOOTER_RE = re.compile(r"\bPage\s+\d+\s+of\s+\d+\b", re.IGNORECASE)


def _strip_page_footers(words: list[dict]) -> list[dict]:
    """Remove words that form 'Page X of Y' sequences from the word list."""
    result = []
    i = 0
    while i < len(words):
        if (
            i + 3 < len(words)
            and words[i]["text"].lower() == "page"
            and words[i + 1]["text"].isdigit()
            and words[i + 2]["text"].lower() == "of"
            and words[i + 3]["text"].isdigit()
        ):
            i += 4
        else:
            result.append(words[i])
            i += 1
    return result


def _cluster_rows(words: list[dict], y_tolerance: int = 7) -> list[list[dict]]:
    """Group words into rows using floor-division bucketing.

    Uses floor division to avoid Python's banker-rounding issue. Tolerance=7
    handles observed within-row y-offsets (up to ~0.6 units) safely. Rows in
    Tata1mg are spaced ~13 units apart, so adjacent rows remain in separate
    buckets (min gap ~6 buckets at tolerance=7).
    """
    buckets: dict[int, list[dict]] = defaultdict(list)
    for w in words:
        key = int(w["top"] / y_tolerance) * y_tolerance
        buckets[key].append(w)
    return [buckets[k] for k in sorted(buckets)]


def _find_col_boundaries(rows: list[list[dict]]) -> dict[str, float] | None:
    """Scan rows for the column header and return x0 boundaries."""
    for row in rows:
        texts = [w["text"].lower() for w in row]
        if "result" in texts and "unit" in texts and "method" in texts:
            def _x(label: str) -> float:
                for w in row:
                    if w["text"].lower() == label:
                        return w["x0"]
                return float("inf")

            return {
                "result": _x("result"),
                "unit": _x("unit"),
                "bio": min(w["x0"] for w in row if w["text"].lower() in ("bio.", "bio")),
                "method": _x("method"),
            }
    return None


def _assign_cols(row_words: list[dict], bounds: dict[str, float]) -> dict[str, list[str]]:
    """Sort words in a row into columns by x0 position."""
    cols: dict[str, list[str]] = {
        "name": [], "result": [], "unit": [], "bio": [], "method": []
    }
    for w in sorted(row_words, key=lambda x: x["x0"]):
        x = w["x0"]
        if x >= bounds["method"]:
            cols["method"].append(w["text"])
        elif x >= bounds["bio"]:
            cols["bio"].append(w["text"])
        elif x >= bounds["unit"]:
            cols["unit"].append(w["text"])
        elif x >= bounds["result"]:
            cols["result"].append(w["text"])
        else:
            cols["name"].append(w["text"])
    return cols


def _parse_metadata(words: list[dict]) -> dict:
    """Extract patient metadata from the word list using x-proximity grouping."""
    meta: dict = {"provider": "Tata1mg"}

    # Reconstruct lines from words sorted by (y, x)
    rows = _cluster_rows(words, y_tolerance=5)
    for row in rows:
        line = " ".join(w["text"] for w in sorted(row, key=lambda x: x["x0"]))

        if "Name" in line and ":" in line and "patient_name" not in meta:
            if m := re.search(r"\bName\s*:\s*(.+?)\s+Client\s+Name", line):
                meta["patient_name"] = m.group(1).strip()
            elif m := re.search(r"\bName\s*:\s*(\S.+)", line):
                meta["patient_name"] = m.group(1).strip()

        if "Age/Gender" in line:
            if m := re.search(r"Age/Gender\s*:\s*(\d+)\s*/\s*(\w+)", line):
                meta["age"] = int(m.group(1))
                meta["sex"] = m.group(2).strip().capitalize()

        if "Collection Date" in line:
            if m := re.search(r"Collection Date\s*:\s*(\S+\s+\S+)", line):
                meta["sample_collected"] = m.group(1).strip()

    return meta


def _clean_ref(text: str) -> str:
    """Remove page-footer fragments like 'Page 3 of 22' from ref range text."""
    return _PAGE_FOOTER_RE.sub("", text).strip()


def _flush(current: dict | None, ref_parts: list[str], results: list[dict]) -> None:
    if current is None:
        return
    joined = _clean_ref(" ".join(ref_parts))
    if joined:
        current["reference_range"] = parse_ref_range(joined)
    results.append(current)


def _calibrate_from_data_row(row_words: list[dict], bounds: dict[str, float]) -> dict[str, float]:
    """Refine bio/method boundaries using the actual x-positions from the first
    data row. The header and data words are not perfectly aligned — the first
    data row's content x-positions are the true column starts for all subsequent
    continuation lines on this page."""
    bio_words = [w for w in row_words if bounds["bio"] - 5 <= w["x0"] < bounds["method"] + 10]
    method_words = [w for w in row_words if w["x0"] >= bounds["method"] - 5]
    refined = dict(bounds)
    if bio_words:
        refined["bio"] = min(w["x0"] for w in bio_words)
    if method_words:
        refined["method"] = min(w["x0"] for w in method_words)
    return refined


def _assign_cols_exact(row_words: list[dict], bounds: dict[str, float]) -> dict[str, list[str]]:
    """Bucket words using exact calibrated boundaries with no tolerance."""
    cols: dict[str, list[str]] = {
        "name": [], "result": [], "unit": [], "bio": [], "method": []
    }
    for w in sorted(row_words, key=lambda x: x["x0"]):
        x = w["x0"]
        if x >= bounds["method"]:
            cols["method"].append(w["text"])
        elif x >= bounds["bio"]:
            cols["bio"].append(w["text"])
        elif x >= bounds["unit"]:
            cols["unit"].append(w["text"])
        elif x >= bounds["result"]:
            cols["result"].append(w["text"])
        else:
            cols["name"].append(w["text"])
    return cols


def _is_footer_row(row_words: list[dict]) -> bool:
    """Return True if this row is a 'Page X of Y' footer."""
    texts = [w["text"].lower() for w in row_words]
    return (
        len(texts) >= 4
        and texts[0] == "page"
        and texts[1].isdigit()
        and texts[2] == "of"
        and texts[3].isdigit()
    )


def _row_y(row: list[dict]) -> float:
    return min(w["top"] for w in row)


def _name_x0(row: list[dict], bounds: dict[str, float]) -> float | None:
    """Return x0 of first name-column word, or None if no name-column words."""
    name_words = [w for w in row if w["x0"] < bounds["result"]]
    return min(w["x0"] for w in name_words) if name_words else None


def _parse_page_results(
    rows: list[list[dict]], bounds: dict[str, float]
) -> list[dict]:
    results: list[dict] = []
    current: dict | None = None
    ref_parts: list[str] = []
    past_header = False
    stop_data = False
    calibrated: dict[str, float] | None = None  # set from first data row
    last_data_y: float | None = None            # y of last data row
    last_name_x0: float | None = None           # x0 of test name on last data row

    for row in rows:
        # Use calibrated bounds for continuation rows, header bounds for detection
        active_bounds = calibrated if calibrated is not None else bounds
        cols = _assign_cols(row, active_bounds)
        name_text = " ".join(cols["name"])
        result_text = " ".join(cols["result"])
        unit_text = " ".join(cols["unit"])
        bio_text = " ".join(cols["bio"])
        method_text = " ".join(cols["method"])

        # Skip until we've seen the column header row
        if not past_header:
            if result_text.lower() == "result":
                past_header = True
            continue

        if stop_data:
            continue

        # Skip blank rows
        if not any([name_text, result_text, bio_text, method_text]):
            continue

        # End-of-data-section markers (Comment:, Interpretation:, etc.)
        if _is_end_section(name_text) and not result_text:
            _flush(current, ref_parts, results)
            current, ref_parts = None, []
            stop_data = True
            continue

        # Skip footer / address lines
        if _is_skip(name_text) and not result_text:
            continue

        # Continuation row: ref-range text only (no test name or value)
        if not name_text and not result_text and (bio_text or method_text):
            if current is not None:
                if bio_text:
                    ref_parts.append(bio_text)
                if method_text:
                    current["method"] = (current["method"] + " " + method_text).strip()
            continue

        # Name-only row: either a group label to skip, or a test name continuation.
        # It's a continuation if:
        #   1. x0 of its first name-column word exactly matches the last data row's name x0
        #   2. y gap from the last data row is within normal line spacing (< 25 units)
        if name_text and not result_text:
            row_x0 = _name_x0(row, active_bounds)
            row_y = _row_y(row)
            if (
                current is not None
                and last_name_x0 is not None
                and last_data_y is not None
                and row_x0 is not None
                and abs(row_x0 - last_name_x0) < 1.0
                and (row_y - last_data_y) < 25
            ):
                current["test_name"] = (current["test_name"] + " " + name_text).strip()
                last_data_y = row_y  # update so a 3-line name also works
            continue

        # Data row: value must be numeric
        if name_text and result_text and parse_numeric(result_text) is not None:
            _flush(current, ref_parts, results)
            # Calibrate bio/method boundaries from this data row's actual x-positions
            calibrated = _calibrate_from_data_row(row, bounds)
            cols = _assign_cols_exact(row, calibrated)
            bio_text = " ".join(cols["bio"])
            method_text = " ".join(cols["method"])
            current = {
                "test_name": " ".join(cols["name"]),
                "value": " ".join(cols["result"]),
                "unit": " ".join(cols["unit"]),
                "method": method_text,
            }
            ref_parts = [bio_text] if bio_text else []
            last_data_y = _row_y(row)
            last_name_x0 = _name_x0(row, calibrated)
            continue

    _flush(current, ref_parts, results)
    return results


class Tata1mgParser(BaseParser):
    def parse(self, pdf_path: str) -> dict:
        metadata: dict = {}
        results: list[dict] = []

        with pdfplumber.open(pdf_path) as pdf:
            for page_idx, page in enumerate(pdf.pages):
                words = _strip_page_footers(page.extract_words())
                if not words:
                    continue

                rows = _cluster_rows(words)

                if page_idx == 0:
                    metadata = _parse_metadata(words)

                bounds = _find_col_boundaries(rows)
                if bounds is None:
                    continue  # No column header on this page (cover/summary page)

                results.extend(_parse_page_results(rows, bounds))

        return {"metadata": metadata, "results": results}
