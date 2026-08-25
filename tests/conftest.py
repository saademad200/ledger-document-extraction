"""Shared fixtures.

`FakeBackend` returns scripted extractions so the whole pipeline can be exercised -- including
its adversarial cases -- without spending quota. Real-backend tests are marked `live` and
deselected by default.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ledger.backends import BackendResult, ContentBlock, Usage
from ledger.schema import DocumentSchema

INVOICE_LINES = [
    "ACME SUPPLIES LTD",
    "Invoice No: INV-2026-0871",
    "Date: 14/03/2026",
    "Subtotal: 1,140.00",
    "VAT 20%: 228.00",
    "TOTAL DUE: 1,368.00",
]

TRUTH: dict[str, Any] = {
    "invoice_number": "INV-2026-0871",
    "invoice_date": "14/03/2026",
    "supplier_name": "ACME SUPPLIES LTD",
    "subtotal": "1,140.00",
    "tax_amount": "228.00",
    "total_amount": "1,368.00",
    "purchase_order_number": None,  # genuinely absent -- the invention test case
}


class FakeBackend:
    """Scripted backend. `responses` is consumed in order; the last one repeats."""

    name = "fake"

    def __init__(self, responses: list[dict[str, Any] | None]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def extract(
        self,
        blocks: list[ContentBlock],
        *,
        system: str,
        json_schema: dict[str, Any] | None = None,
        model: str = "claude-sonnet-5",
    ) -> BackendResult:
        idx = min(len(self.calls), len(self.responses) - 1)
        payload = self.responses[idx]
        self.calls.append({"system": system, "model": model, "n_blocks": len(blocks)})
        return BackendResult(
            structured=payload,
            text="",
            usage=Usage(input_tokens=100, output_tokens=50),
            cost_usd=0.001,
            model=model,
            backend=self.name,
        )


@pytest.fixture
def invoice_schema() -> DocumentSchema:
    return DocumentSchema.model_validate(
        {
            "id": "invoice.v1",
            "name": "Supplier invoice",
            "locale": "en",
            "date_order": "DMY",
            "fields": [
                {"name": "invoice_number", "type": "string", "required": True,
                 "description": "The invoice number.", "nullable": False,
                 "aliases": ["Invoice No"]},
                {"name": "invoice_date", "type": "date", "required": True,
                 "description": "The date the invoice was issued.",
                 "aliases": ["Date"]},
                {"name": "supplier_name", "type": "string", "required": True,
                 "description": "The company that issued the invoice."},
                {"name": "subtotal", "type": "money",
                 "description": "Total before tax.", "aliases": ["Subtotal"]},
                {"name": "tax_amount", "type": "money",
                 "description": "Tax or VAT charged.", "aliases": ["VAT"]},
                {"name": "total_amount", "type": "money", "required": True,
                 "description": "The total amount due.", "aliases": ["TOTAL DUE"]},
                {"name": "purchase_order_number", "type": "string",
                 "description": "Buyer's purchase order number, if the invoice shows one.",
                 "aliases": ["Purchase Order", "PO Number"]},
            ],
            "rules": [
                {"name": "totals_add_up", "kind": "sum",
                 "fields": ["subtotal", "tax_amount"], "target": "total_amount",
                 "tolerance": 0.01, "severity": "warning"},
            ],
        }
    )


@pytest.fixture
def invoice_pdf(tmp_path: Path) -> Path:
    from reportlab.pdfgen import canvas

    path = tmp_path / "invoice.pdf"
    c = canvas.Canvas(str(path), pagesize=(595, 400))
    c.setFont("Helvetica", 12)
    for i, line in enumerate(INVOICE_LINES):
        c.drawString(40, 350 - i * 40, line)
    c.save()
    return path


@pytest.fixture
def scanned_invoice_png(tmp_path: Path) -> Path:
    """An image: no text layer, so anchoring cannot run. Used for the no_text path."""
    from PIL import Image, ImageDraw

    path = tmp_path / "invoice.png"
    img = Image.new("RGB", (700, 280), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(INVOICE_LINES):
        draw.text((30, 20 + i * 40), line, fill="black")
    img.save(path)
    return path


@pytest.fixture
def perfect_extraction() -> dict[str, Any]:
    return dict(TRUTH)


@pytest.fixture(autouse=True)
def isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keep every test's transcript cache out of the repo and out of other tests."""
    monkeypatch.chdir(tmp_path)
    yield
