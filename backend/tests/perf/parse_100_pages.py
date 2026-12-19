"""Requirement 14.1 smoke check: upload a generated ~100-page DOCX and time the parse job.

Usage: python parse_100_pages.py http://127.0.0.1:8010   (local backend with fake providers)
The document is generated here (synthetic text); no customer document is used.
"""
import io
import sys
import time

import docx
import httpx
from docx.enum.text import WD_BREAK

PAGES, LIMIT_S = 100, 180
HEADERS = {"X-Goog-IAP-JWT-Assertion": "e2e-consultant"}  # local test token, not a credential


def make_doc() -> bytes:
    d = docx.Document()
    for page in range(1, PAGES + 1):
        d.add_heading(f"Section {page}", level=1)
        for line in range(12):
            d.add_paragraph(f"The vendor shall provide service item {page}.{line} with documented "
                            "controls, monitoring, reporting and support during the contract term.")
        d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def main(base: str) -> int:
    data = make_doc()
    with httpx.Client(base_url=base, headers=HEADERS, timeout=60) as c:
        pid = c.post("/projects", json={"name": "parse 100", "customer_name": "Perf"}).json()["id"]
        start = time.perf_counter()
        c.post(f"/projects/{pid}/files", files={"file": ("rfp100.docx", data)}).raise_for_status()
        while True:
            status = c.get(f"/projects/{pid}/files").json()[0]["parse_status"]
            if status in ("PARSED", "FAILED") or time.perf_counter() - start > LIMIT_S * 2:
                break
            time.sleep(0.2)
        elapsed = time.perf_counter() - start
        outline = c.get(f"/projects/{pid}/outline").json() if status == "PARSED" else []
    print(f"parse_status={status} pages={PAGES} bytes={len(data)} outline_files={len(outline)} "
          f"elapsed_s={elapsed:.2f} limit_s={LIMIT_S}")
    return 0 if status == "PARSED" and elapsed < LIMIT_S else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
