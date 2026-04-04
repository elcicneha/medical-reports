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


def parse_ref_range(text: str) -> str | dict:
    """Parse a reference range string.

    If the text contains labelled entries (e.g. "Adult: 0.2-1.3",
    "Neonate: 1.0-10.5" on separate lines or inline), returns a dict
    keyed by label. Otherwise returns the stripped string as-is.
    """
    text = text.strip()
    # Match patterns like "Label: value" or "Label value" where label
    # starts with a capital letter and value contains digits/ranges
    labelled = re.findall(
        r"([A-Z][A-Za-z\s()]+?)\s*:?\s*([\d.<>≤≥\-–\s]+(?:[\d.]+))",
        text,
    )
    if len(labelled) >= 2:
        return {label.strip(): value.strip() for label, value in labelled}
    return text
