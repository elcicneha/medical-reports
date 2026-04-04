"""
PDF extraction comparison across pdfplumber, pymupdf, pypdf, camelot, tabula.
Runs each library on all 4 lab report PDFs and saves results to ./extraction_results/
"""

import os, json, warnings
warnings.filterwarnings("ignore")

PDFS = [
    "OrangeHealth.pdf",
    "Redcliffe.pdf",
    "Tata1mg.pdf",
    "Thyrocare.pdf",
]
OUT_DIR = "extraction_results"
os.makedirs(OUT_DIR, exist_ok=True)


# ── helpers ──────────────────────────────────────────────────────────────────

def save(name, pdf, content):
    slug = pdf.replace(".pdf", "")
    path = os.path.join(OUT_DIR, f"{slug}__{name}.txt")
    with open(path, "w") as f:
        f.write(content)
    print(f"  saved → {path}")


# ── 1. pdfplumber ─────────────────────────────────────────────────────────────

def run_pdfplumber(pdf):
    import pdfplumber
    out = []
    with pdfplumber.open(pdf) as doc:
        for i, page in enumerate(doc.pages):
            out.append(f"\n{'='*60}\nPAGE {i+1}\n{'='*60}")

            # raw text
            text = page.extract_text() or ""
            out.append("\n--- raw text ---\n" + text)

            # tables (preserves cell structure)
            tables = page.extract_tables()
            if tables:
                out.append(f"\n--- {len(tables)} table(s) detected ---")
                for t_idx, table in enumerate(tables):
                    out.append(f"\n[Table {t_idx+1}]")
                    for row in table:
                        out.append(" | ".join(str(c or "").strip() for c in row))
    return "\n".join(out)


# ── 2. pymupdf ────────────────────────────────────────────────────────────────

def run_pymupdf(pdf):
    import fitz
    out = []
    doc = fitz.open(pdf)
    for i, page in enumerate(doc):
        out.append(f"\n{'='*60}\nPAGE {i+1}\n{'='*60}")

        # plain text
        text = page.get_text("text")
        out.append("\n--- plain text ---\n" + text)

        # text with layout blocks (preserves spatial grouping)
        blocks = page.get_text("blocks")
        out.append(f"\n--- {len(blocks)} text block(s) ---")
        for b in blocks:
            # b = (x0, y0, x1, y1, text, block_no, block_type)
            snippet = b[4].strip().replace("\n", " ")
            if snippet:
                out.append(f"  [{b[5]}] ({int(b[0])},{int(b[1])})→({int(b[2])},{int(b[3])}): {snippet}")

        # find tables via pymupdf's built-in table finder
        try:
            tabs = page.find_tables()
            if tabs.tables:
                out.append(f"\n--- {len(tabs.tables)} table(s) via pymupdf finder ---")
                for t_idx, tab in enumerate(tabs.tables):
                    out.append(f"\n[Table {t_idx+1}]")
                    for row in tab.extract():
                        out.append(" | ".join(str(c or "").strip() for c in row))
        except Exception as e:
            out.append(f"\n(table finder error: {e})")

    doc.close()
    return "\n".join(out)


# ── 3. pypdf ──────────────────────────────────────────────────────────────────

def run_pypdf(pdf):
    from pypdf import PdfReader
    out = []
    reader = PdfReader(pdf)
    for i, page in enumerate(reader.pages):
        out.append(f"\n{'='*60}\nPAGE {i+1}\n{'='*60}")
        text = page.extract_text() or ""
        out.append(text)
    return "\n".join(out)


# ── 4. camelot ────────────────────────────────────────────────────────────────

def run_camelot(pdf):
    import camelot
    out = []

    for flavor in ("lattice", "stream"):
        out.append(f"\n{'='*60}\nCAMELOT flavor={flavor}\n{'='*60}")
        try:
            tables = camelot.read_pdf(pdf, pages="all", flavor=flavor)
            out.append(f"  {len(tables)} table(s) found")
            for t_idx, table in enumerate(tables):
                out.append(f"\n[Table {t_idx+1}  page={table.page}  accuracy={table.accuracy:.1f}%]")
                df = table.df
                for _, row in df.iterrows():
                    out.append(" | ".join(str(v).strip() for v in row))
        except Exception as e:
            out.append(f"  ERROR: {e}")

    return "\n".join(out)


# ── 5. tabula-py ──────────────────────────────────────────────────────────────

def run_tabula(pdf):
    import tabula
    out = []

    for method in ("lattice", "stream"):
        out.append(f"\n{'='*60}\nTABULA method={method}\n{'='*60}")
        try:
            dfs = tabula.read_pdf(pdf, pages="all", lattice=(method == "lattice"),
                                  stream=(method == "stream"), silent=True)
            out.append(f"  {len(dfs)} table(s) found")
            for t_idx, df in enumerate(dfs):
                out.append(f"\n[Table {t_idx+1}]")
                out.append(df.to_string(index=False))
        except Exception as e:
            out.append(f"  ERROR: {e}")

    return "\n".join(out)


# ── run all ───────────────────────────────────────────────────────────────────

EXTRACTORS = {
    "pdfplumber": run_pdfplumber,
    "pymupdf":    run_pymupdf,
    "pypdf":      run_pypdf,
    "camelot":    run_camelot,
    "tabula":     run_tabula,
}

for pdf in PDFS:
    if not os.path.exists(pdf):
        print(f"SKIP (not found): {pdf}")
        continue
    print(f"\n{'#'*60}\n{pdf}\n{'#'*60}")
    for name, fn in EXTRACTORS.items():
        print(f"  running {name}...")
        try:
            result = fn(pdf)
            save(name, pdf, result)
        except Exception as e:
            msg = f"FATAL ERROR in {name}: {e}"
            print(f"  {msg}")
            save(name, pdf, msg)

print(f"\nDone. Results in ./{OUT_DIR}/")
