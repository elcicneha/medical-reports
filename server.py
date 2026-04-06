#!/usr/bin/env python3
"""Local server for the Lab Report Viewer.

Serves viewer.html and accepts PDF uploads for extraction.

Usage:
    python server.py            # starts on http://localhost:8765
    python server.py --port 9000
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).parent

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".png":  "image/png",
    ".ico":  "image/x-icon",
}


class Handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path.lstrip("/") or "viewer.html"
        file_path = ROOT / path
        if not file_path.exists() or not file_path.is_file():
            self.send_error(404, f"Not found: {path}")
            return
        self._serve_file(file_path)

    def do_POST(self):
        if urlparse(self.path).path != "/extract":
            self.send_error(404)
            return

        content_length = int(self.headers.get("Content-Length", 0))
        if content_length == 0:
            self._json_error(400, "empty_body", "No PDF data received.")
            return

        pdf_bytes = self.rfile.read(content_length)

        # Determine a safe filename from the X-Filename header (sent by the browser)
        raw_name = self.headers.get("X-Filename", "upload.pdf")
        safe_name = Path(raw_name).name  # strip any path components
        if not safe_name.lower().endswith(".pdf"):
            safe_name += ".pdf"

        # Save PDF to uploads/
        uploads_dir = ROOT / "uploads"
        uploads_dir.mkdir(exist_ok=True)
        pdf_path = uploads_dir / safe_name
        pdf_path.write_bytes(pdf_bytes)

        # Run extractor, saving JSON + updating results/reports.js
        results_dir = ROOT / "results"
        results_dir.mkdir(exist_ok=True)
        try:
            result = subprocess.run(
                [sys.executable, str(ROOT / "extract.py"), str(pdf_path), "-o", str(results_dir)],
                capture_output=True,
                text=True,
            )

            stderr = result.stderr.strip()

            if "unknown provider" in stderr or "undefined" in stderr:
                pdf_path.unlink(missing_ok=True)  # don't keep unrecognised uploads
                self._json_error(400, "unsupported_lab",
                                 "Could not recognise the lab from this PDF. "
                                 "Supported labs: Tata 1mg, Thyrocare.")
                return

            # Read the written JSON file (extract.py writes <stem>.json to results/)
            stem = pdf_path.stem
            json_path = results_dir / f"{stem}.json"
            if not json_path.exists():
                self._json_error(500, "extraction_failed",
                                 stderr or "Extraction produced no output.")
                return

            data = json.loads(json_path.read_text(encoding="utf-8"))
            self._json_ok(data)

        except Exception as e:
            self._json_error(500, "server_error", str(e))

    # ── helpers ───────────────────────────────────────────────────────────────

    def _serve_file(self, path: Path):
        content = path.read_bytes()
        self.send_response(200)
        mime = MIME.get(path.suffix.lower(), "application/octet-stream")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self._cors()
        self.end_headers()
        self.wfile.write(content)

    def _json_ok(self, data):
        body = json.dumps(data, ensure_ascii=False, indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json_error(self, code: int, error: str, message: str):
        body = json.dumps({"error": error, "message": message}).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def log_message(self, fmt, *args):  # noqa: N802
        print(f"  {self.address_string()}  {fmt % args}")


def main():
    ap = argparse.ArgumentParser(description="Local server for Lab Report Viewer")
    ap.add_argument("--port", type=int, default=8765, help="Port to listen on (default 8765)")
    args = ap.parse_args()

    print(f"\n  Lab Report Viewer — local server")
    print(f"  Open  →  http://localhost:{args.port}\n")
    HTTPServer(("", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
