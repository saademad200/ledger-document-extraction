"""Shared fixtures.

`FakeBackend` returns scripted extractions so the whole pipeline can be exercised -- including
its adversarial cases -- without spending quota. Real-backend tests are marked `live` and
deselected by default.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, settings

from ledger.backends import CONTEXT_ISOLATION, BackendResult, ContentBlock, Usage
from ledger.schema import DocumentSchema

# --- hypothesis profiles -------------------------------------------------------------------
# `ci` is the default and is fully deterministic: `derandomize=True` derives the example
# sequence from the test itself, so a property test either fails on every run or on none --
# a property test that flakes is a property test nobody trusts. No example database either,
# so a run never depends on what a previous run happened to find. `dev` is for hunting: many
# more examples, a fresh seed each run, and the on-disk database so a failure replays.
settings.register_profile(
    "ci",
    max_examples=100,
    derandomize=True,
    database=None,
    deadline=None,  # CI boxes are slow and uneven; a wall-clock deadline is a flake source
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile("dev", max_examples=1000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))



@pytest.fixture(autouse=True, scope="session")
def _ledger_data_dir_is_temporary(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """No test writes into the real per-user data folder (the CLI isolation folder lives
    there): every run gets a fresh one."""
    previous = os.environ.get("LEDGER_DATA_DIR")
    os.environ["LEDGER_DATA_DIR"] = str(tmp_path_factory.mktemp("ledger-data"))
    yield
    if previous is None:
        os.environ.pop("LEDGER_DATA_DIR", None)
    else:
        os.environ["LEDGER_DATA_DIR"] = previous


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
    context_isolation = CONTEXT_ISOLATION  # stands in for an isolated backend

    def __init__(
        self,
        responses: list[dict[str, Any] | None],
        *,
        reported_model: str | Callable[[str], str | None] | None = None,
    ) -> None:
        """`reported_model` is what the backend claims served each call: None (says
        nothing, like a transcript cached before 0.1.1), a fixed id, or a function of the
        requested id."""
        self.responses = responses
        self.calls: list[dict[str, Any]] = []
        self.reported_model = reported_model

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
            reported_model=(
                self.reported_model(model) if callable(self.reported_model)
                else self.reported_model
            ),
        )


def build_invoice_schema() -> DocumentSchema:
    """The shared test schema, as a plain function: test helpers that need its version hash
    (a certificate is bound to it) can call this outside a fixture."""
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
def invoice_schema() -> DocumentSchema:
    return build_invoice_schema()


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
