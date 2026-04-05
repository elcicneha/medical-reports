import re
from abc import ABC, abstractmethod

import fitz
from rapidocr_onnxruntime import RapidOCR

_ocr = RapidOCR()

BRAND_KEYWORDS = {
    "tata1mg": "tata1mg",
    "1mg": "tata1mg",
    "orangehealth": "orange_health",
    "redcliffe": "redcliffe",
    "thyrocare": "thyrocare",
}

# Logo images are typically in this size range (pixels).
# Full-page scans (>1500px) are deprioritized — processed last.
_LOGO_MAX_DIM = 1500


def _match_brand(text: str) -> str | None:
    """Search text for a known brand keyword. Returns provider slug or None."""
    lower = text.lower()
    for keyword, provider in BRAND_KEYWORDS.items():
        if keyword in lower:
            return provider
    return None


def _collect_images(doc: fitz.Document, max_pages: int = 3) -> list[tuple[int, dict]]:
    """Collect extractable images from the first `max_pages` pages.

    Returns list of (xref, image_info) sorted so logo-sized images come first.
    Skips inline images (xref=0) since extract_image() can't handle them.
    Deduplicates by xref (same image reused across pages).
    """
    seen_xrefs: set[int] = set()
    images: list[tuple[int, int, int]] = []  # (xref, width, height)

    for page_idx in range(min(max_pages, len(doc))):
        page = doc[page_idx]
        for img in page.get_images(full=True):
            xref = img[0]
            if xref == 0 or xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            info = doc.extract_image(xref)
            images.append((xref, info["width"], info["height"]))

    # Sort: logo-sized images first, full-page backgrounds last
    images.sort(key=lambda x: 0 if max(x[1], x[2]) < _LOGO_MAX_DIM else 1)
    return images


def detect_provider(pdf_path: str) -> str:
    """Detect the lab provider from a PDF by OCR-ing embedded images.

    Collects images from pages 1-3, then OCRs them one by one (logo-sized
    first) until a brand keyword is found. Returns the provider slug
    (e.g. "tata1mg", "orange_health") or "undefined".
    """
    doc = fitz.open(pdf_path)
    images = _collect_images(doc, max_pages=3)

    for xref, width, height in images:
        img_data = doc.extract_image(xref)
        result, _ = _ocr(img_data["image"])
        if result is None:
            continue
        # result is list of [bbox, text, confidence]
        ocr_text = " ".join(item[1] for item in result)
        provider = _match_brand(ocr_text)
        if provider is not None:
            doc.close()
            return provider

    doc.close()
    return "undefined"


class BaseParser(ABC):
    @abstractmethod
    def parse(self, pdf_path: str) -> dict:
        """Parse a PDF and return structured results.

        Returns dict with "metadata" and "results" keys matching the
        output schema defined in EXTRACTION_PLAN.md.
        """
        ...


def parse_numeric(val_str: str) -> float | None:
    """Try to parse a string as a float. Returns None on failure."""
    try:
        return float(val_str.strip())
    except (ValueError, AttributeError):
        return None


# Matches an atomic range value: comparator+number or number-range
_RANGE_RE = re.compile(
    r"(?:[<>≤≥]=?|>/=)\s*[\d.]+(?:\s*[-–]\s*[\d.]+)?"  # comparator form
    r"|[\d.]+\s*[-–]\s*[\d.]+"                           # pure range form
)

# Text between two ranges that indicates they're part of the same compound range
_COMPOUND_BRIDGE_RE = re.compile(r"^\s*\S*\s+(?:and|to)\s*$", re.IGNORECASE)

# A label-like token: capitalized word(s) preceded by whitespace or start
_NEXT_LABEL_RE = re.compile(r"(?:^|(?<=\s))[A-Z][A-Za-z]")


def _split_by_ranges(text: str, fallback_label: str = "") -> dict | None:
    """Try to split text into label→value pairs using range-value positions.

    For each detected range, the label is everything from the end of the
    previous range up to the range start. The value is the range itself plus
    any trailing unit token (e.g. "mg/L") before the next label begins.

    If the first range has no preceding label text, `fallback_label` is used
    (pass the colon-detected parent label so it isn't lost).

    Returns None if fewer than 2 labelled entries are found.
    """
    raw_matches = list(_RANGE_RE.finditer(text))
    if len(raw_matches) < 2:
        return None

    # Merge consecutive atomic ranges that are bridged by "and"/"to" (+ optional unit)
    # e.g. "> 1 mg/L and < 3 mg/L" → one compound match spanning both
    range_matches = []
    skip_next = False
    for i, rm in enumerate(raw_matches):
        if skip_next:
            skip_next = False
            continue
        if i + 1 < len(raw_matches):
            between = text[rm.end():raw_matches[i + 1].start()]
            if _COMPOUND_BRIDGE_RE.match(between):
                # Merge: extend this match's span to include the next range
                class _MergedMatch:
                    def __init__(self, start, end, txt):
                        self._start, self._end, self._text = start, end, txt
                    def start(self): return self._start
                    def end(self): return self._end
                    def group(self): return self._text[self._start:self._end]
                range_matches.append(_MergedMatch(rm.start(), raw_matches[i + 1].end(), text))
                skip_next = True
                continue
        range_matches.append(rm)

    if len(range_matches) < 2:
        return None

    result = {}
    for i, rm in enumerate(range_matches):
        label_start = range_matches[i - 1].end() if i > 0 else 0
        label = text[label_start:rm.start()].strip().strip(":,;-").strip()
        if not label:
            label = fallback_label if i == 0 else None

        # Value: range match + optional unit before the next label or range
        next_start = range_matches[i + 1].start() if i + 1 < len(range_matches) else len(text)
        tail = text[rm.end():next_start]
        # Keep a trailing unit token attached to value if it doesn't look like a label
        unit_match = re.match(r"\s+(\S+?)(?=\s+[A-Z]|\s*$)", tail)
        if unit_match and not re.match(r"[A-Z][a-z]", unit_match.group(1)):
            value = (rm.group() + " " + unit_match.group(1)).strip()
        else:
            value = rm.group().strip()

        if label:
            result[label] = value

    return result if len(result) >= 2 else None


def parse_ref_range(text: str) -> str | dict:
    """Parse a reference range string.

    Strategy:
    1. Try colon-based label detection (e.g. "Adult: 0.2-1.3").
       For each colon-detected entry, sub-split its value using range patterns
       in case multiple ranges were merged (e.g. "200-499, Very High>=500").
    2. If colon detection finds fewer than 2 entries, fall back to pure
       range-pattern detection (handles no-colon formats like "Label value").
    """
    text = text.strip()

    label_re = re.compile(r"(?:^|(?<=\s))[A-Z][A-Za-z\s()\-]+?:")
    colon_matches = list(label_re.finditer(text))
    if len(colon_matches) >= 2:
        result = {}
        # Preserve any range-containing text before the first colon-label
        prefix = text[:colon_matches[0].start()].strip().rstrip(",").strip()
        if prefix:
            result[""] = prefix
        for i, m in enumerate(colon_matches):
            label = m.group().rstrip(":").strip()
            value_start = m.end()
            value_end = colon_matches[i + 1].start() if i + 1 < len(colon_matches) else len(text)
            value = text[value_start:value_end].strip().rstrip(",").strip()
            # Sub-split value if it contains multiple ranges (merged entries)
            sub = _split_by_ranges(value, fallback_label=label)
            if sub:
                result.update(sub)
            else:
                result[label] = value
        return result

    # Fallback: range-pattern detection for no-colon formats
    range_split = _split_by_ranges(text)
    if range_split:
        return range_split

    return text
