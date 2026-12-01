"""Render report.html to an A4 PDF with Chromium, then report its page count and any dashes."""
import pathlib
import re
import sys

from playwright.sync_api import sync_playwright
from pypdf import PdfReader

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE / "report.html"
OUT = HERE / (sys.argv[1] if len(sys.argv) > 1 else "TSYP14_Phase2_Report_Connected_Nursery_Tank.pdf")

FOOTER = (
    '<div style="width:100%; font-family: Inter, sans-serif; font-size:6.8pt; color:#6b787d; '
    'padding: 0 16mm; display:flex; justify-content:space-between;">'
    '<span>Connected Nursery Tank · TSYP14 IAS Technical Challenge, Phase 2</span>'
    '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>'
)

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(SRC.as_uri(), wait_until="networkidle")
    page.pdf(
        path=str(OUT),
        format="A4",
        print_background=True,
        display_header_footer=True,
        header_template="<div></div>",
        footer_template=FOOTER,
        margin={"top": "14mm", "bottom": "15mm", "left": "16mm", "right": "16mm"},
    )
    browser.close()

reader = PdfReader(str(OUT))
text = "\n".join(pg.extract_text() or "" for pg in reader.pages)
dashes = [m.group(0) for m in re.finditer(r".{0,30}[\u2013\u2014].{0,30}", text)]
print(f"{OUT.name}: {len(reader.pages)} pages")
print("em or en dashes:", dashes or "none")
