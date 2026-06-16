import re

import pdfplumber

from .base import BaseParser, parse_ref_range

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

# Lines that are never test data
_SKIP_RE = re.compile(
    r"^(?:Patient Name|DOB/Age/Gender|Patient ID|Referred By"
    r"|Sample Type|Client|Bill Date|Barcode No|Report Date|Sample Received)\s*:"
    r"|^Test Description"
    r"|^(?:BIOCHEMISTRY|HEMATOLOGY|CLINICAL PATHOLOGY) REPORT$"
    r"|^Super Advance Full"
    r"|^(?:RBC|WBC|PLATELET) PARAMETERS$"
    r"|^DIFFERENTIAL LEUCOCYTE COUNT$"
    r"|^Absolute leukocyte counts$"
    r"|^(?:PHYSICAL|CHEMICAL|MICROSCOPIC) EXAMIN"
    r"|^Urine Routine and Microscopic"
)

# Triggers that set skip_rest = True for the rest of the page
_SKIP_TRIGGER_RE = re.compile(
    r"^(?:Interpretation|Comments\s*:|Note:|Risk Stratification)",
    re.IGNORECASE,
)

_FOOTER_RE = re.compile(r"^\d{2}-[A-Za-z]{3}-\d{4}.*Page \d")

# Primary data line: test_name  value  unit  [ref]
# value allows range like "2-3" (microscopy counts)
_DATA_RE = re.compile(
    r"^(.+?)\s+([\d.]+(?:-[\d.]+)?)\s+(\S+)(?:\s+(.+))?$"
)

# Greedy version used when re-matching after a suspicious hit
# Unit must look like a real medical unit (letters/digits/%, /, ^, µ, .)
_DATA_RE_GREEDY = re.compile(
    r"^(.+)\s+([\d.]+(?:-[\d.]+)?)\s+([\w%µ/^.]+)(?:\s+(.+))?$"
)

# Data line with value only (no unit, no ref): e.g. "Mentzer Index 22.4"
_DATA_RE_NO_UNIT = re.compile(r"^(.+?)\s+([\d.]+)$")

# Qualitative tests where value is a known non-numeric keyword
_QUAL_RE = re.compile(
    r"^(.+?)\s+(Negative|Absent|Clear|Normal|Positive|Present|Trace"
    r"|Pale\s+\w+)(?:\s+(.+))?$",
    re.IGNORECASE,
)

_METHOD_RE = re.compile(r"^Method\s*:\s*(.*)", re.IGNORECASE)

# Detects appended ref-range label on a method-line tail.
# Requires a SINGLE capitalised word immediately before " : digit/comparator"
# so "Enzymatic - Cholesterol Oxidase Borderline : 200-239" splits at "Borderline"
# and NOT at "Cholesterol" (which has no colon following it).
_METHOD_REF_RE = re.compile(
    r"^(.+?)\s+([A-Z][a-z]+\s*:\s*[\d<>≤≥].*)$"
)

# Ref-continuation: "LABEL : value"  or  "LABEL value_starting_with_digit_or_comparator"
_REF_COLON_RE = re.compile(r"^([A-Za-z][A-Za-z /()-]*?)\s*:\s*(.+)$")
_REF_NOCOLON_RE = re.compile(
    r"^([A-Za-z][A-Za-z /()-]*?)\s+([<>≤≥]\s*[\d].+|[\d][\d.\s-]+.*)$"
)

# Quick check: line has range content — gates ref-continuation logic
_HAS_RANGE_RE = re.compile(r"[<>≤≥]\s*[\d]|[\d]\s*[-–]\s*[\d]")

# An "invalid" unit that indicates the data regex fired on a group-label line:
#   unit starts with '(' — e.g. "CA 125 (Ovarian Cancer Marker)"
#   unit is a plain English word (CamelCase, no slash/percent/caret/digit)
#   e.g. "Vitamin D 25 Hydroxy" where the group label matches with unit "Hydroxy"
_BAD_UNIT_RE = re.compile(r"^\(|^[A-Z][a-z]+$")

# A suspicious ref_inline hints that the data regex matched the wrong value:
#   the real value+unit appears inside the "ref" position
_SUSPICIOUS_REF_RE = re.compile(r"[\d.]+\s+\w+/\w+")

# Qualitative ref-label words that should NOT start a new test entry
_QUAL_LABEL_WORDS = {
    "normal", "high", "low", "optimal", "borderline", "desirable",
    "very", "near",
}

# Characters that mark a name as a ref-continuation line, not a test name
_NAME_SUFFIX_CHARS = frozenset((">", "<", "≤", "≥", ":"))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _parse_metadata(text: str) -> dict:
    meta: dict = {"provider": "Redcliffe"}

    m = re.search(r"Patient Name\s*:\s*(.+?)(?:\s{2,}|Bill Date|\n)", text)
    meta["patient_name"] = m.group(1).strip() if m else ""

    m = re.search(r"DOB/Age/Gender\s*:\s*(\d+)\s*Y/(\w+)", text)
    if m:
        meta["age"] = int(m.group(1))
        meta["sex"] = m.group(2)

    m = re.search(r"Sample Collected\s*:\s*(.+?)(?:\s{2,}|\n|$)", text)
    meta["sample_collected"] = m.group(1).strip() if m else ""

    return meta


def _parse_ref_lines(lines: list[str]) -> "str | dict | None":
    """Convert accumulated ref-range lines into a string or labelled dict."""
    if not lines:
        return None

    # Single-line: delegate entirely to the shared helper for clean output
    if len(lines) == 1:
        return parse_ref_range(lines[0].strip())

    # Multi-line: try to extract label→value pairs from each line
    entries: dict[str, str] = {}
    for line in lines:
        line = line.strip()
        m = _REF_COLON_RE.match(line) or _REF_NOCOLON_RE.match(line)
        if m:
            entries[m.group(1).strip()] = m.group(2).strip()
        # else: skip unrecognised lines (pure numbers, garbled table cells)

    if entries:
        return entries if len(entries) > 1 else list(entries.values())[0]
    # Fallback: join and use the shared helper
    return parse_ref_range(" ".join(lines))


def _flush(current: dict | None, results: list[dict]) -> None:
    """Finalise current_test and append to results."""
    if current is None:
        return
    ref = _parse_ref_lines(current.get("ref_parts") or [])
    entry: dict = {
        "test_name": current["test_name"].strip(),
        "value": current["value"],
    }
    if current.get("unit") is not None:
        entry["unit"] = current["unit"]
    if current.get("method"):
        entry["method"] = current["method"].strip()
    if ref is not None:
        entry["reference_range"] = ref
    results.append(entry)


def _is_comparator_suffix(name: str) -> bool:
    """Return True if name ends with a comparator/colon (indicates a ref line)."""
    stripped = name.rstrip()
    return bool(stripped) and stripped[-1] in (">", "<", "≤", "≥", ":")


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

class RedcliffeParser(BaseParser):
    """Parser for Redcliffe lab report PDFs (pdfplumber raw-text approach)."""

    def parse(self, pdf_path: str) -> dict:
        metadata: dict = {}
        results: list[dict] = []
        # current_test is carried across pages (cross-page method continuation)
        current: dict | None = None

        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text() or ""
                if not text.strip():
                    continue

                # Skip non-data pages
                if "Health Summary" in text or "Health Advisory" in text:
                    continue
                col_header = "Test Description"
                if col_header not in text:
                    continue

                # Extract metadata once (from first data page)
                if not metadata:
                    metadata = _parse_metadata(text)

                lines = text.splitlines()
                header_idx = next(
                    (i for i, ln in enumerate(lines) if col_header in ln), None
                )
                if header_idx is None:
                    continue

                skip_rest = False

                for line in lines[header_idx + 1 :]:
                    if not line.strip():
                        continue

                    # 1. Footer
                    if _FOOTER_RE.match(line):
                        continue

                    # 2. Skip triggers (Interpretation / Comments / Note / Risk tables)
                    if _SKIP_TRIGGER_RE.match(line):
                        _flush(current, results)
                        current = None
                        skip_rest = True
                        continue

                    if skip_rest:
                        continue

                    # 3. Explicit skip list
                    if _SKIP_RE.match(line):
                        continue

                    # 4. Method line
                    mm = _METHOD_RE.match(line)
                    if mm:
                        tail = mm.group(1).strip()
                        # Strip redundant nested "Method :" prefix (PDF artifact)
                        tail = re.sub(r"^(?:Method\s*:\s*)+", "", tail).strip()
                        # Split method text from any appended ref-range label.
                        # _METHOD_REF_RE requires a SINGLE word before " : digit"
                        # so "Enzymatic - Cholesterol Oxidase Borderline : 200-239"
                        # correctly splits at "Borderline", not at "Cholesterol".
                        rm = _METHOD_REF_RE.match(tail)
                        if rm:
                            method_text = rm.group(1).strip()
                            ref_tail = rm.group(2).strip()
                        else:
                            method_text = tail
                            ref_tail = ""
                        if current is not None:
                            current["method"] = method_text
                            if ref_tail:
                                current.setdefault("ref_parts", []).append(ref_tail)
                        continue

                    # 5. Numeric data line — checked BEFORE ref-continuation so
                    #    "RBC Count 4.2 10^3/µl 3.8-4.8" isn't stolen as a ref entry
                    dm = _DATA_RE.match(line)
                    if dm:
                        name = dm.group(1).rstrip()
                        value = dm.group(2)
                        unit = dm.group(3)
                        ref_inline = dm.group(4) or ""

                        # Guard A: name ends with comparator/colon → ref line
                        if _is_comparator_suffix(name):
                            if current is not None:
                                current.setdefault("ref_parts", []).append(
                                    line.strip()
                                )
                            continue

                        # Guard B: unit looks like an English word or starts with '('
                        # → the regex fired on a group-label line (skip it).
                        if _BAD_UNIT_RE.match(unit):
                            continue

                        # Guard C: unit is "-" and ref_inline starts with a letter
                        # AND contains a digit+unit pattern → likely a chemical name
                        # like "Vitamin D 25 - Hydroxy 5.77 ng/mL ...".
                        # Re-match with a greedy regex requiring a real medical unit.
                        if (
                            unit == "-"
                            and ref_inline
                            and re.match(r"^[A-Za-z]", ref_inline)
                            and _SUSPICIOUS_REF_RE.search(ref_inline)
                        ):
                            dm2 = _DATA_RE_GREEDY.match(line)
                            if dm2:
                                name = dm2.group(1).rstrip()
                                value = dm2.group(2)
                                unit = dm2.group(3)
                                ref_inline = dm2.group(4) or ""

                        _flush(current, results)
                        current = {
                            "test_name": name,
                            "value": value,
                            "unit": unit,
                            "ref_parts": [ref_inline] if ref_inline else [],
                        }
                        continue

                    # 6. Value-only data line (no unit/ref): e.g. "Mentzer Index 22.4"
                    dm3 = _DATA_RE_NO_UNIT.match(line)
                    if dm3:
                        name = dm3.group(1).rstrip()
                        # Guard: name ends with comparator → ref continuation
                        if _is_comparator_suffix(name):
                            if current is not None:
                                current.setdefault("ref_parts", []).append(
                                    line.strip()
                                )
                            continue
                        _flush(current, results)
                        current = {
                            "test_name": name,
                            "value": dm3.group(2),
                            "ref_parts": [],
                        }
                        continue

                    # 7. Qualitative data line (Negative, Absent, etc.)
                    qm = _QUAL_RE.match(line)
                    if qm:
                        name = qm.group(1).rstrip()
                        val = qm.group(2).strip()
                        tail = (qm.group(3) or "").strip()
                        # Guard: single ref-label words must not start new tests
                        if name.lower().split()[0] in _QUAL_LABEL_WORDS:
                            if current is not None:
                                current.setdefault("ref_parts", []).append(
                                    line.strip()
                                )
                            continue
                        _flush(current, results)
                        current = {
                            "test_name": name,
                            "value": val,
                            "ref_parts": [tail] if tail else [],
                        }
                        continue

                    # 8. Ref-range continuation: line has range content AND a label
                    if current is not None and _HAS_RANGE_RE.search(line):
                        m_colon = _REF_COLON_RE.match(line)
                        m_nocolon = _REF_NOCOLON_RE.match(line)
                        if m_colon or m_nocolon:
                            current.setdefault("ref_parts", []).append(line.strip())
                            continue
                        # Pure numeric range with no label (e.g. "130-159")
                        if re.match(r"^[\d.]+\s*[-–]\s*[\d.]+$", line.strip()):
                            current.setdefault("ref_parts", []).append(line.strip())
                            continue

                    # 9. Test-name continuation (previous name ended mid-word)
                    if current is not None:
                        prev = current["test_name"].rstrip()
                        if prev and prev[-1] in ("-", "("):
                            current["test_name"] = prev + line.strip()
                            continue

                    # Otherwise: section header / group label / unrecognised — skip

        # Flush the final pending test
        _flush(current, results)

        return {"metadata": metadata, "results": results}
