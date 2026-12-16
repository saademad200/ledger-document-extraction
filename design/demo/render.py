#!/usr/bin/env python3
"""Render the plugin's demo image, plugin/images/demo.png, from one real run.

Inputs, all in this folder:
  inv-0002.jpg              the generated invoice photo the plugin read (train split)
  inv-0002-result.json      extract_document's result, exactly as returned
  inv-0002-gold.json        the generated values, from the corpus manifest

Writes demo.html here (the source; it links the photo and the fonts, embeds neither) and the
PNG into the plugin, which its README shows.
Rendered with headless Chrome in a throwaway profile, then re-encoded with Pillow so that the
same inputs, fonts and Chrome version give the same bytes.

    python3 -I design/demo/render.py
"""

from __future__ import annotations

import hashlib
import html
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE.parent.parent / "plugin" / "images" / "demo.png"
WIDTH = 1760  # twice GitHub's README column, about 880 px
CHROME = "google-chrome"

# Free fonts, linked by path rather than embedded, so no font file is redistributed.
FONTS = {
    "LedgerSans": [("/usr/share/fonts/truetype/lato/Lato-Regular.ttf", 400),
                   ("/usr/share/fonts/truetype/lato/Lato-Bold.ttf", 700)],
    "LedgerMono": [("/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf", 400)],
}

# Tokens from design/DESIGN.md.
GROUND, PAPER, INK, HEADER, ROWS, AMBER = (
    "#1F4A3A", "#F4F7EF", "#173B2F", "#2E5A49", "#9DB4A6", "#D98E1F")

LABELS = {
    "invoice_number": "Invoice number",
    "invoice_date": "Invoice date",
    "supplier_name": "Supplier name",
    "subtotal": "Subtotal",
    "tax_amount": "Tax amount",
    "total_amount": "Total amount",
    "purchase_order_number": "Purchase order number",
}
DECISIONS = {"auto_accept": "accepted", "review": "review"}


def first_sentence(text: str) -> tuple[str, bool]:
    head, dot, rest = text.partition(". ")
    return (head + "." if dot else text), bool(rest)


def page(result: dict, gold: dict) -> str:
    e = html.escape
    rows, cut = [], False
    for f in result["fields"]:
        reason, was_cut = first_sentence(f["reasons"][0])
        cut |= was_cut
        decision = DECISIONS[f["decision"]]
        value = e(str(f["value"]))
        expected = gold["gold"].get(f["name"])
        note = ""
        if f["name"] == "subtotal" and str(f["value"]) != str(expected):
            note = f'<div class="note">generated value {e(str(expected))}</div>'
        rows.append(
            f'<tr class="{decision}"><td class="field">{e(LABELS[f["name"]])}</td>'
            f'<td class="value">{value}{note}</td><td class="decision">{decision}</td>'
            f'<td class="reason">{e(reason)}</td></tr>')
    faces = "\n".join(
        f'@font-face {{ font-family: {name}; font-weight: {weight}; '
        f'src: url("file://{path}"); }}'
        for name, files in FONTS.items() for path, weight in files)
    threshold = f'{result["threshold"]:.4f}'
    cut_note = " The last reason is cut to its first sentence." if cut else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Ledger plugin demo</title>
<style>
{faces}
html, body {{ margin: 0; background: {GROUND}; }}
body {{ width: {WIDTH}px; font-family: LedgerSans; color: {INK}; }}
.card {{ margin: 56px; background: {PAPER}; border-radius: 20px; padding: 52px 60px 44px; }}
h1 {{ margin: 0; font-size: 46px; font-weight: 700; line-height: 1.15; }}
.sub {{ margin: 12px 0 0; font-size: 28px; color: {HEADER}; line-height: 1.4; }}
.body {{ display: grid; grid-template-columns: 500px 1fr; gap: 52px; margin-top: 40px;
         align-items: start; }}
figure {{ margin: 0; }}
figure img {{ display: block; width: 500px; border: 2px solid {ROWS}; }}
figcaption {{ margin-top: 14px; font-size: 24px; line-height: 1.4; color: {HEADER}; }}
table {{ width: 100%; border-collapse: collapse; }}
th {{ text-align: left; font-size: 24px; font-weight: 700; color: {HEADER};
      padding: 0 14px 12px; border-bottom: 6px double {HEADER}; }}
td {{ padding: 18px 14px; border-bottom: 2px solid {ROWS}; vertical-align: top;
      font-size: 26px; line-height: 1.35; }}
td.field {{ width: 190px; }}
td.value {{ width: 250px; font-family: LedgerMono; font-size: 25px; }}
td.decision {{ width: 110px; font-weight: 700; }}
td.reason {{ font-size: 24px; color: {HEADER}; }}
tr.review td.field {{ box-shadow: inset 8px 0 0 {AMBER}; padding-left: 26px; }}
tr.accepted td.field {{ padding-left: 26px; }}
th:first-child {{ padding-left: 26px; }}
.note {{ margin-top: 6px; font-family: LedgerSans; font-size: 24px; color: {HEADER}; }}
.foot {{ margin-top: 36px; padding-top: 22px; border-top: 2px solid {ROWS};
         font-size: 24px; line-height: 1.5; color: {HEADER}; }}
</style></head>
<body><div class="card">
<h1>One invoice photo, read by the Ledger plugin</h1>
<p class="sub">Each field comes back with its value, a decision and the reason. Ledger
accepts a field only under its certificate; every other field goes to review.</p>
<div class="body">
<figure><img src="inv-0002.jpg" alt="A blurred, slightly rotated photo of a generated invoice
from Orion Fabrication SARL.">
<figcaption>{e(result["doc_id"])}.jpg, a generated invoice photo from the train split. Ledger
read its text with OCR.</figcaption></figure>
<table><thead><tr><th>Field</th><th>Value returned</th><th>Decision</th><th>Reason</th></tr>
</thead><tbody>
{chr(10).join(rows)}
</tbody></table>
</div>
<div class="foot">Ledger 0.2.1 plugin on Claude Code 2.1.348, 16 December 2026. Certificate
{e(result["certificate_id"])}, Tier 1: an expected-error bound, not a guarantee; threshold
{threshold}. One document, not an accuracy measurement. Four of the five fields in review were
right; the subtotal was misread. Reasons are Ledger's own words.{cut_note}</div>
</div></body></html>
"""


def render(src: Path, out: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ledger-demo-") as tmp:
        shot = Path(tmp) / "shot.png"
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
             "--disable-extensions", f"--user-data-dir={tmp}/profile",
             "--force-device-scale-factor=1", "--allow-file-access-from-files",
             f"--window-size={WIDTH},2000", f"--screenshot={shot}", src.as_uri()],
            check=True, capture_output=True, timeout=120)
        image = Image.open(shot).convert("RGB")
    # Crop below the card: the last row holding paper colour, plus the card's margin.
    paper = tuple(int(PAPER[i:i + 2], 16) for i in (1, 3, 5))
    px = image.load()
    x = WIDTH // 2
    bottom = max(y for y in range(image.height) if px[x, y] == paper)
    image = image.crop((0, 0, WIDTH, bottom + 1 + 56))
    image.save(out, format="PNG", optimize=True)


def main() -> int:
    for files in FONTS.values():
        for path, _ in files:
            if not Path(path).is_file():
                print(f"missing font {path}; install it or change FONTS", file=sys.stderr)
                return 1
    result = json.loads((HERE / "inv-0002-result.json").read_text("utf-8"))
    gold = json.loads((HERE / "inv-0002-gold.json").read_text("utf-8"))
    photo = hashlib.sha256((HERE / "inv-0002.jpg").read_bytes()).hexdigest()
    if not (photo == result["doc_hash"] == gold["doc_hash"]):
        print("the photo is not the document the result was read from", file=sys.stderr)
        return 1
    src = HERE / "demo.html"
    src.write_text(page(result, gold), encoding="utf-8")
    OUT.parent.mkdir(exist_ok=True)
    render(src, OUT)
    print(f"wrote {src.name} and {OUT.relative_to(HERE.parent.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
