#!/usr/bin/env python3
"""Generate the native-text invoice corpus pre-registered in
`docs/preregistration/P2-native-invoices.md`.

**What this is.** Synthetic supplier invoices rendered as native-text PDFs, with difficulty
that occurs in real native invoices: several dates and several totals on one page,
document-level discounts and shipping, several VAT rates, payments on account, long tables
that run over pages with carried-forward subtotals, buyer and reference blocks, and eight
layouts. It exists so the invoice schema can be calibrated on native-text pages at all: the
clean set from `scripts/make_corpus.py` scored 100% and could not be calibrated
(`docs/RESULTS.md`).

**What it is not.** Real-world evidence. The generator shares an author with the
extractor's prompts. Every number measured on it is labelled synthetic, and the pre-registration
fixes the feature list, the seed and the success rule before any model call.

**Frozen.** The pre-registration records this file's SHA-256, the seed, the size and the
resulting split-manifest hash. Generate once; do not regenerate with another seed or change
the difficulty after the first live result.

Deterministic: reportlab runs in invariant mode, so the same seed gives the same bytes, the
same content hashes and the same splits on any machine with the same reportlab version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_corpus import ITEMS, MONTHS, SUPPLIERS, _money, _q

SEED = 20261215
N_DOCUMENTS = 380
CORPUS_NAME = "native-invoices"

# Country -> VAT or sales-tax rates in common use. The first is the standard rate.
TAX_RATES: dict[str, list[Decimal]] = {
    "GB": [Decimal("0.20"), Decimal("0.05")],
    "DE": [Decimal("0.19"), Decimal("0.07")],
    "NL": [Decimal("0.21"), Decimal("0.09")],
    "FR": [Decimal("0.20"), Decimal("0.055")],
    "US": [Decimal("0.0725"), Decimal("0.08875")],
    "AU": [Decimal("0.10")],
    "JP": [Decimal("0.10"), Decimal("0.08")],
}
EU = {"DE", "NL", "FR"}

EXTRA_ITEMS = [
    "Installation labour (hours)",
    "Site survey",
    "Calibration service",
    "Spare parts kit",
    "Annual maintenance contract",
    "Freight insurance",
    "Safety gloves (box of 50)",
    "Thermal insulation roll",
    "Copper pipe 15mm x 3m",
    "LED panel 600x600",
    "Server rack shelf",
    "Training session (half day)",
    "Replacement gasket set",
    "Packaging materials",
    "Software licence (1 seat, 12 months)",
    "Pallet hire",
    "Inspection report",
    "Stainless fasteners assortment",
]
SPECS = [
    "grade A",
    "size M",
    "lot 4471",
    "colour grey",
    "rev. C",
    "batch 2291",
    "as per quote",
    "delivered to site 4",
    "ref. drawing 118-B",
    "per agreed schedule",
]

BUYERS = [
    ("Harbourside Retail Ltd", "GB"),
    ("Greenfield Facilities GmbH", "DE"),
    ("Lakeview Hospitality BV", "NL"),
    ("Summit Engineering Inc", "US"),
    ("Redwood Clinics Pty", "AU"),
    ("Bellmont Schools Trust", "GB"),
    ("Kinsale Foods SARL", "FR"),
    ("Northgate Motors KK", "JP"),
]
STREETS = [
    "Mill Lane",
    "Station Road",
    "Harbour Street",
    "Park Avenue",
    "Kingsway",
    "Bridge Street",
    "Market Place",
    "Industrial Way",
]
CITIES = [
    "Northbridge",
    "Easton",
    "Westmere",
    "Southport",
    "Ashford",
    "Lakeside",
    "Riverton",
    "Highfield",
]

INVOICE_NUMBER_LABELS = ["Invoice No.", "Invoice number", "Invoice #", "Document Number"]
INVOICE_DATE_LABELS = ["Invoice date", "Date", "Date of issue", "Issue date"]
DUE_LABELS = ["Due date", "Payment due", "Due"]
DELIVERY_LABELS = ["Delivery date", "Date of supply"]
PO_LABELS = ["Purchase Order", "PO number", "Your order", "Order ref."]
CUSTOMER_LABELS = ["Customer No.", "Account No."]
SUBTOTAL_LABELS = ["Subtotal", "Net total", "Total excl. VAT", "Net amount"]
PAYABLE_LABELS = ["TOTAL DUE", "Amount due", "Total", "Balance Payable", "Invoice total"]
DISCOUNT_RATES = [Decimal("0.02"), Decimal("0.03"), Decimal("0.05"), Decimal("0.10")]

# Feature probabilities, as pre-registered.
P = {
    "due_date": 0.85,
    "delivery_date": 0.50,
    "order_date_if_po": 0.50,
    "discount": 0.30,
    "shipping": 0.25,
    "multi_rate": 0.30,
    "reverse_charge_eu": 0.50,
    "deposit": 0.15,
    "carried_forward_if_multipage": 0.50,
    "ship_to": 0.30,
    "customer_no": 0.70,
    "delivery_note": 0.40,
    "footer_legal_name": 0.60,
    "bank_details": 0.70,
    "payment_line": 0.40,
    "po": 0.45,
}

# --- page geometry (points, A4) -----------------------------------------------------------
WIDTH, HEIGHT = 595.2756, 841.8898
LEFT, RIGHT = 50.0, WIDTH - 50.0
TOP = HEIGHT - 50.0
TABLE_BOTTOM = 112.0  # rows never go below this; the footer lives underneath
ROW, WRAPPED_ROW = 15.0, 26.0
TOTAL_ROW = 16.0
CONTINUATION_START = TOP - 70.0


@dataclass
class Line:
    description: str
    qty: int
    unit: Decimal
    rate: Decimal
    total: Decimal

    @property
    def wrapped(self) -> bool:
        return len(self.description) > 44


@dataclass
class NativeInvoice:
    doc_id: str
    supplier: str
    country: str
    locale: str
    date_order: str
    currency: str
    buyer: str
    buyer_country: str
    invoice_number: str
    issue: date
    date_style: int
    lines: list[Line]
    po_number: str | None
    layout: int
    labels: dict[str, str]
    due: date | None = None
    delivery: date | None = None
    order_date: date | None = None
    discount_rate: Decimal = Decimal(0)
    shipping: Decimal = Decimal(0)
    reverse_charge: bool = False
    deposit: Decimal = Decimal(0)
    carried_forward: bool = False
    cf_printed: bool = False
    ship_to: bool = False
    customer_no: str | None = None
    delivery_note: str | None = None
    footer_legal_name: bool = False
    bank_details: bool = False
    payment_line: bool = False
    supplier_address: tuple[str, str] = ("", "")
    buyer_address: tuple[str, str] = ("", "")
    ship_address: tuple[str, str] = ("", "")
    supplier_vat: str = ""
    buyer_vat: str = ""
    company_no: str = ""
    iban: str = ""
    # Filled by `compute()`.
    items_total: Decimal = Decimal(0)
    discount: Decimal = Decimal(0)
    net_by_rate: dict[Decimal, Decimal] = field(default_factory=dict)
    tax_by_rate: dict[Decimal, Decimal] = field(default_factory=dict)
    subtotal: Decimal = Decimal(0)
    tax: Decimal = Decimal(0)
    gross: Decimal = Decimal(0)
    total: Decimal = Decimal(0)
    n_pages: int = 1

    # --- arithmetic ---------------------------------------------------------------------

    def compute(self) -> None:
        rates = sorted({ln.rate for ln in self.lines}, reverse=True)
        by_rate = {
            r: _q(sum((ln.total for ln in self.lines if ln.rate == r), Decimal(0))) for r in rates
        }
        self.items_total = _q(sum(by_rate.values(), Decimal(0)))
        # A document-level discount reduces the taxable amount of every rate group.
        net = {r: _q(v * (1 - self.discount_rate)) for r, v in by_rate.items()}
        self.discount = _q(self.items_total - sum(net.values(), Decimal(0)))
        if self.shipping:
            standard = rates[0]
            net[standard] = _q(net[standard] + self.shipping)
        self.net_by_rate = net
        self.subtotal = _q(sum(net.values(), Decimal(0)))
        if self.reverse_charge:
            self.tax_by_rate = {Decimal(0): Decimal("0.00")}
        else:
            self.tax_by_rate = {r: _q(v * r) for r, v in net.items()}
        self.tax = _q(sum(self.tax_by_rate.values(), Decimal(0)))
        self.gross = _q(self.subtotal + self.tax)
        self.total = _q(self.gross - self.deposit)

    # --- display ------------------------------------------------------------------------

    def money(self, value: Decimal) -> str:
        text = _money(abs(value), self.locale, self.currency)
        return f"-{text}" if value < 0 else text

    def show_date(self, d: date) -> str:
        return display_date(d, self.date_order, self.date_style)

    def gold(self) -> dict[str, Any]:
        """Ground truth in the form the page displays it (see `make_corpus.Invoice.gold`)."""
        return {
            "invoice_number": self.invoice_number,
            "invoice_date": self.show_date(self.issue),
            "supplier_name": self.supplier,
            "subtotal": self.money(self.subtotal),
            "tax_amount": self.money(self.tax),
            "total_amount": self.money(self.total),
            "purchase_order_number": self.po_number,
        }

    def features(self) -> list[str]:
        f = []
        for name, on in (
            ("due_date", self.due is not None),
            ("delivery_date", self.delivery is not None),
            ("order_date", self.order_date is not None),
            ("discount", self.discount_rate > 0),
            ("shipping", self.shipping > 0),
            ("multi_rate", len(self.net_by_rate) > 1),
            ("reverse_charge", self.reverse_charge),
            ("deposit", self.deposit > 0),
            ("multi_page", self.n_pages > 1),
            ("carried_forward", self.cf_printed),
            ("ship_to", self.ship_to),
            ("customer_no", self.customer_no is not None),
            ("delivery_note", self.delivery_note is not None),
            ("footer_legal_name", self.footer_legal_name),
            ("bank_details", self.bank_details),
            ("payment_line", self.payment_line),
        ):
            if on:
                f.append(name)
        return f


def display_date(d: date, order: str, style: int) -> str:
    """The date as this supplier prints it.

    Suppliers that write month-first use the month name: `03/04/2025` read under the
    schema's day-first order is a different date, and gold must mean one date only.
    """
    y, m, dd = f"{d.year}", f"{d.month:02d}", f"{d.day:02d}"
    if order == "MDY":
        return f"{MONTHS[d.month - 1]} {d.day}, {y}"
    if order == "YMD":
        return f"{y}-{m}-{dd}" if style != 1 else f"{y}/{m}/{dd}"
    if style == 0:
        return f"{dd}/{m}/{y}"
    if style == 1:
        return f"{dd}.{m}.{y}"
    return f"{d.day} {MONTHS[d.month - 1]} {y}"


# --- generation ----------------------------------------------------------------------------


def _address(rng: random.Random) -> tuple[str, str]:
    return (
        f"{rng.randint(1, 240)} {rng.choice(STREETS)}",
        f"{rng.choice(CITIES)} {rng.randint(10, 99)}{rng.randint(100, 999)}",
    )


def _vat_id(rng: random.Random, country: str) -> str:
    return f"{country}{rng.randint(100000000, 999999999)}"


def _n_lines(rng: random.Random) -> int:
    u = rng.random()
    if u < 0.45:
        return rng.randint(1, 5)
    if u < 0.75:
        return rng.randint(6, 12)
    return rng.randint(13, 30)


def make_invoice(rng: random.Random, index: int) -> NativeInvoice:
    supplier, country, locale, order, currency = rng.choice(SUPPLIERS)
    buyer, buyer_country = rng.choice([b for b in BUYERS if b[0] != supplier])
    rates = TAX_RATES[country]
    multi_rate = len(rates) > 1 and rng.random() < P["multi_rate"]

    lines: list[Line] = []
    catalogue = ITEMS + EXTRA_ITEMS
    for _ in range(_n_lines(rng)):
        item = rng.choice(catalogue)
        if rng.random() < 0.4:
            item = f"{item} - {rng.choice(SPECS)}, {rng.choice(SPECS)}"
        qty = rng.randint(1, 40)
        unit = _q(Decimal(rng.randint(150, 48000)) / 100)
        rate = rng.choice(rates) if multi_rate else rates[0]
        lines.append(Line(item, qty, unit, rate, _q(unit * qty)))
    if multi_rate and len({ln.rate for ln in lines}) == 1 and len(lines) > 1:
        # "Several rates" must mean several rates on the page.
        lines[-1].rate = rates[1] if lines[-1].rate == rates[0] else rates[0]

    issue = date(rng.randint(2024, 2026), rng.randint(1, 12), rng.randint(1, 28))
    po = None
    if rng.random() < P["po"]:
        po = rng.choice(
            [
                f"PO-{rng.randint(10000, 99999)}",
                f"{rng.randint(10000000, 99999999)}",
                f"4500{rng.randint(100000, 999999)}",
            ]
        )

    inv = NativeInvoice(
        doc_id=f"nat-{index:04d}",
        supplier=supplier,
        country=country,
        locale=locale,
        date_order=order,
        currency=currency,
        buyer=buyer,
        buyer_country=buyer_country,
        invoice_number=rng.choice(
            [
                f"INV-{rng.randint(2024, 2026)}-{rng.randint(100, 9999):04d}",
                f"{rng.randint(100000, 999999)}",
                f"IN{rng.randint(10000, 99999)}/{rng.randint(1, 12):02d}",
                f"INV{rng.randint(10000, 99999)}",
            ]
        ),
        issue=issue,
        date_style=rng.randint(0, 2),
        lines=lines,
        po_number=po,
        layout=rng.randint(0, 7),
        labels={
            "number": rng.choice(INVOICE_NUMBER_LABELS),
            "date": rng.choice(INVOICE_DATE_LABELS),
            "due": rng.choice(DUE_LABELS),
            "delivery": rng.choice(DELIVERY_LABELS),
            "po": rng.choice(PO_LABELS),
            "customer": rng.choice(CUSTOMER_LABELS),
            "subtotal": rng.choice(SUBTOTAL_LABELS),
            "payable": rng.choice(PAYABLE_LABELS),
            "title": rng.choice(["INVOICE", "TAX INVOICE"]),
        },
    )
    if rng.random() < P["due_date"]:
        inv.due = issue + timedelta(days=rng.choice([14, 30, 45, 60]))
    if rng.random() < P["delivery_date"]:
        inv.delivery = issue - timedelta(days=rng.randint(1, 12))
    if po and rng.random() < P["order_date_if_po"]:
        inv.order_date = issue - timedelta(days=rng.randint(3, 40))
    if rng.random() < P["discount"]:
        inv.discount_rate = rng.choice(DISCOUNT_RATES)
    if rng.random() < P["shipping"]:
        inv.shipping = _q(Decimal(rng.randint(500, 9500)) / 100)
    # Reverse charge puts every line at 0%, so it is drawn only on single-rate invoices.
    inv.reverse_charge = (
        not multi_rate
        and country in EU
        and buyer_country in EU
        and buyer_country != country
        and rng.random() < P["reverse_charge_eu"]
    )
    inv.carried_forward = rng.random() < P["carried_forward_if_multipage"]
    inv.ship_to = rng.random() < P["ship_to"]
    if rng.random() < P["customer_no"]:
        inv.customer_no = rng.choice(
            [f"C-{rng.randint(10000, 99999)}", f"CUST{rng.randint(1000, 9999)}"]
        )
    if rng.random() < P["delivery_note"]:
        inv.delivery_note = f"DN-{rng.randint(100000, 999999)}"
    inv.footer_legal_name = rng.random() < P["footer_legal_name"]
    inv.bank_details = rng.random() < P["bank_details"]
    inv.supplier_address = _address(rng)
    inv.buyer_address = _address(rng)
    inv.ship_address = _address(rng)
    inv.supplier_vat = _vat_id(rng, country)
    inv.buyer_vat = _vat_id(rng, buyer_country)
    inv.company_no = f"{rng.randint(1000000, 9999999):08d}"
    # Check digits 00 never validate, so no generated IBAN can name a real account.
    inv.iban = (
        f"{country}00 LEDG {rng.randint(1000, 9999)} {rng.randint(1000, 9999)} "
        f"{rng.randint(1000, 9999)}"
    )

    inv.compute()
    if rng.random() < P["deposit"]:
        # Never half: a deposit equal to the balance would print one figure twice.
        inv.deposit = _q(
            inv.gross
            * rng.choice([Decimal("0.2"), Decimal("0.25"), Decimal("0.3"), Decimal("0.4")])
        )
        inv.compute()
    if inv.deposit and inv.labels["payable"] in {"Total", "Invoice total"}:
        # After a payment on account the payable line is the balance, never the invoice total.
        inv.labels["payable"] = "Amount due"
    inv.payment_line = rng.random() < P["payment_line"]
    return inv


# --- rendering -----------------------------------------------------------------------------


def _wrap(text: str) -> tuple[str, str]:
    if len(text) <= 44:
        return text, ""
    cut = text.rfind(" ", 0, 44)
    cut = cut if cut > 0 else 44
    return text[:cut], text[cut:].strip()


def _rate_text(rate: Decimal) -> str:
    pct = (rate * 100).normalize()
    return f"{pct:f}%"


def _paginate(lines: list[Line], first_start: float, totals_height: float) -> list[list[Line]]:
    """Rows per page, and an empty last page when the totals do not fit after the rows."""
    pages: list[list[Line]] = [[]]
    y = first_start
    for ln in lines:
        h = WRAPPED_ROW if ln.wrapped else ROW
        if y - h < TABLE_BOTTOM + 18:  # leave room for the carried-forward row
            pages.append([])
            y = CONTINUATION_START
        pages[-1].append(ln)
        y -= h
    if y - totals_height < 84:  # the totals must clear the footer
        pages.append([])
    return pages


def _totals_rows(inv: NativeInvoice) -> list[tuple[str, str, bool]]:
    rows: list[tuple[str, str, bool]] = []
    if inv.discount_rate or inv.shipping:
        rows.append(("Items total", inv.money(inv.items_total), False))
    if inv.discount_rate:
        rows.append((f"Discount {_rate_text(inv.discount_rate)}", inv.money(-inv.discount), False))
    if inv.shipping:
        rows.append(("Shipping", inv.money(inv.shipping), False))
    rows.append((inv.labels["subtotal"], inv.money(inv.subtotal), False))
    tax_word = (
        "VAT"
        if inv.country in {"GB", "DE", "NL", "FR"}
        else ("GST" if inv.country == "AU" else "Tax")
    )
    if inv.reverse_charge:
        rows.append((f"{tax_word} 0% (reverse charge)", inv.money(inv.tax), False))
    elif len(inv.tax_by_rate) > 1:
        for rate, amount in inv.tax_by_rate.items():
            base = inv.money(inv.net_by_rate[rate])
            rows.append((f"{tax_word} {_rate_text(rate)} on {base}", inv.money(amount), False))
        rows.append((f"Total {tax_word}", inv.money(inv.tax), False))
    else:
        (rate,) = inv.tax_by_rate
        rows.append((f"{tax_word} {_rate_text(rate)}", inv.money(inv.tax), False))
    if inv.deposit:
        rows.append(("Total incl. " + tax_word, inv.money(inv.gross), False))
        rows.append(("Less paid on account", inv.money(-inv.deposit), False))
    rows.append((inv.labels["payable"], inv.money(inv.total), True))
    return rows


def render_pdf(inv: NativeInvoice, path: Path) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    header_style, meta_style, totals_style = (
        inv.layout & 1,
        (inv.layout >> 1) & 1,
        (inv.layout >> 2) & 1,
    )
    tax_word = (
        "VAT"
        if inv.country in {"GB", "DE", "NL", "FR"}
        else ("GST" if inv.country == "AU" else "Tax")
    )

    # --- header ---
    y = TOP
    if header_style == 0:
        c.setFont("Helvetica-Bold", 16)
        c.drawString(LEFT, y, inv.supplier)
        c.setFont("Helvetica-Bold", 18)
        c.drawRightString(RIGHT, y, inv.labels["title"])
        c.setFont("Helvetica", 9)
        for text in (*inv.supplier_address, f"{tax_word} No. {inv.supplier_vat}"):
            y -= 12
            c.drawString(LEFT, y, text)
    else:
        c.setFont("Helvetica-Bold", 20)
        c.drawString(LEFT, y, inv.labels["title"])
        c.setFont("Helvetica-Bold", 13)
        c.drawRightString(RIGHT, y, inv.supplier)
        c.setFont("Helvetica", 9)
        for text in (*inv.supplier_address, f"{tax_word} No. {inv.supplier_vat}"):
            y -= 12
            c.drawRightString(RIGHT, y, text)
    y -= 30

    # --- buyer block ---
    block_top = y
    c.setFont("Helvetica-Bold", 9)
    c.drawString(LEFT, y, "Bill to")
    c.setFont("Helvetica", 10)
    y -= 13
    c.drawString(LEFT, y, inv.buyer)
    c.setFont("Helvetica", 9)
    for text in inv.buyer_address:
        y -= 12
        c.drawString(LEFT, y, text)
    if inv.reverse_charge:
        y -= 12
        c.drawString(LEFT, y, f"{tax_word} No. {inv.buyer_vat}")
    buyer_bottom = y
    if inv.ship_to:
        sy = block_top
        c.setFont("Helvetica-Bold", 9)
        c.drawString(LEFT + 170, sy, "Ship to")
        c.setFont("Helvetica", 9)
        for text in (inv.buyer, *inv.ship_address):
            sy -= 12
            c.drawString(LEFT + 170, sy, text)

    # --- reference block ---
    meta: list[tuple[str, str]] = [
        (inv.labels["number"], inv.invoice_number),
        (inv.labels["date"], inv.show_date(inv.issue)),
    ]
    if inv.due:
        meta.append((inv.labels["due"], inv.show_date(inv.due)))
    if inv.delivery:
        meta.append((inv.labels["delivery"], inv.show_date(inv.delivery)))
    if inv.customer_no:
        meta.append((inv.labels["customer"], inv.customer_no))
    if inv.po_number:
        meta.append((inv.labels["po"], inv.po_number))
    if inv.order_date:
        meta.append(("Order date", inv.show_date(inv.order_date)))
    if inv.delivery_note:
        meta.append(("Delivery note", inv.delivery_note))

    if meta_style == 0:
        my = block_top
        for label, value in meta:
            c.setFont("Helvetica", 9)
            c.drawString(360, my, label)
            c.setFont("Helvetica-Bold", 9)
            c.drawRightString(RIGHT, my, value)
            my -= 14
        y = min(buyer_bottom, my) - 22
    else:
        y = buyer_bottom - 26
        cell_w = (RIGHT - LEFT) / 4
        for start in range(0, len(meta), 4):
            row = meta[start : start + 4]
            for k, (label, value) in enumerate(row):
                x = LEFT + k * cell_w
                c.rect(x, y - 16, cell_w, 30, stroke=1, fill=0)
                c.setFont("Helvetica", 7)
                c.drawString(x + 4, y + 5, label)
                c.setFont("Helvetica-Bold", 9)
                c.drawString(x + 4, y - 9, value)
            y -= 34
        y -= 16

    totals = _totals_rows(inv)
    totals_height = TOTAL_ROW * len(totals) + 70
    pages = _paginate(inv.lines, y - 22, totals_height)
    inv.n_pages = len(pages)
    multi_rate = len(inv.net_by_rate) > 1

    def table_header(ty: float) -> float:
        c.setFont("Helvetica-Bold", 9)
        c.drawString(LEFT, ty, "Description")
        c.drawRightString(330, ty, "Qty")
        c.drawRightString(410, ty, "Unit price")
        if multi_rate:
            c.drawRightString(455, ty, tax_word)
        c.drawRightString(RIGHT, ty, "Amount")
        ty -= 6
        c.line(LEFT, ty, RIGHT, ty)
        return ty - 16

    def footer(page_no: int) -> None:
        c.setFont("Helvetica", 7.5)
        if inv.footer_legal_name:
            c.drawString(
                LEFT,
                72,
                f"{inv.supplier} · Company no. {inv.company_no} · "
                f"{tax_word} No. {inv.supplier_vat}",
            )
        if inv.bank_details:
            c.drawString(LEFT, 60, f"Bank: IBAN {inv.iban} · BIC LEDG{inv.country}XX")
        if inv.n_pages > 1:
            c.drawRightString(RIGHT, 48, f"Page {page_no} of {inv.n_pages}")
        c.setFont("Helvetica", 7)
        c.drawString(
            LEFT, 30, "Synthetic document generated for benchmark purposes. Not a real invoice."
        )

    running = Decimal(0)
    y = table_header(y)
    for page_index, rows in enumerate(pages):
        if page_index > 0:
            y = TOP
            c.setFont("Helvetica", 9)
            c.drawString(
                LEFT, y, f"{inv.supplier} · {inv.labels['number']} {inv.invoice_number} (continued)"
            )
            y -= 26
            if inv.carried_forward and running and rows:
                inv.cf_printed = True
                c.drawRightString(410, y, "Brought forward")
                c.drawRightString(RIGHT, y, inv.money(running))
                y -= 18
            if rows:
                y = table_header(y)
        c.setFont("Helvetica", 9)
        for ln in rows:
            first, second = _wrap(ln.description)
            c.drawString(LEFT, y, first)
            c.drawRightString(330, y, str(ln.qty))
            c.drawRightString(410, y, inv.money(ln.unit))
            if multi_rate:
                c.drawRightString(455, y, _rate_text(ln.rate))
            c.drawRightString(RIGHT, y, inv.money(ln.total))
            if second:
                y -= 11
                c.drawString(LEFT + 8, y, second)
            y -= ROW
            running = _q(running + ln.total)
        last = page_index == len(pages) - 1
        if not last:
            if inv.carried_forward and running and pages[page_index + 1]:
                c.setFont("Helvetica-Bold", 9)
                c.drawRightString(410, TABLE_BOTTOM, "Carried forward")
                c.drawRightString(RIGHT, TABLE_BOTTOM, inv.money(running))
            footer(page_index + 1)
            c.showPage()
            continue

        # --- totals, on the last page ---
        y -= 8
        c.line(300, y, RIGHT, y)
        y -= 16
        if totals_style == 1:
            box_top = y + 12
            box_bottom = y - TOTAL_ROW * len(totals) + 8
            c.rect(300, box_bottom, RIGHT - 300, box_top - box_bottom, stroke=1, fill=0)
        for label, value, strong in totals:
            c.setFont("Helvetica-Bold" if strong else "Helvetica", 10 if strong else 9)
            if totals_style == 0:
                c.drawRightString(440, y, f"{label}:")
            else:
                c.drawString(308, y, label)
            c.drawRightString(RIGHT - (6 if totals_style == 1 else 0), y, value)
            y -= TOTAL_ROW
        y -= 10
        c.setFont("Helvetica", 9)
        if inv.reverse_charge:
            c.drawString(LEFT, y, "Reverse charge: VAT to be accounted for by the recipient.")
            y -= 13
        if inv.payment_line:
            when = f"by {inv.show_date(inv.due)}" if inv.due else "within 30 days"
            c.drawString(
                LEFT, y, f"Please pay {inv.money(inv.total)} {when}, quoting {inv.invoice_number}."
            )
        footer(page_index + 1)
        c.showPage()
    c.save()


# --- gold validity ---------------------------------------------------------------------------


def check_document(inv: NativeInvoice, pdf_path: Path) -> list[str]:
    """Problems that would make this document's gold untrustworthy. Empty means sound.

    Run on every document at build time: a gold value that is not printed, that does not
    mean the generator's own number under the schema's normalisation, or a page without a
    usable native text layer would put the scorer's error on the model.
    """
    from pypdf import PdfReader

    from ledger.ingest import usable_text
    from ledger.normalise import normalise

    problems: list[str] = []
    reader = PdfReader(str(pdf_path))
    texts = [p.extract_text() or "" for p in reader.pages]
    if len(texts) != inv.n_pages:
        problems.append(f"{len(texts)} pages rendered, {inv.n_pages} planned")
    for i, t in enumerate(texts, 1):
        if not usable_text(t):
            problems.append(f"page {i} has no usable native text")
    flat = " ".join(" ".join(texts).split())

    gold = inv.gold()
    for name, value in gold.items():
        if value is not None and " ".join(str(value).split()) not in flat:
            problems.append(f"{name} {value!r} is not printed")

    # Under the schema's own settings (configs/invoice.json: locale en, day-first).
    truth: dict[str, object] = {
        "subtotal": inv.subtotal,
        "tax_amount": inv.tax,
        "total_amount": inv.total,
    }
    for name, expected in truth.items():
        got = normalise(gold[name], "money", locale="en", date_order="DMY")
        if got != expected:
            problems.append(f"{name} {gold[name]!r} normalises to {got!r}, not {expected}")
    got_date = normalise(gold["invoice_date"], "date", locale="en", date_order="DMY")
    if got_date != inv.issue:
        problems.append(
            f"invoice_date {gold['invoice_date']!r} normalises to {got_date!r}, not {inv.issue}"
        )

    # The arithmetic the page states.
    if _q(inv.subtotal + inv.tax) != inv.gross or _q(inv.gross - inv.deposit) != inv.total:
        problems.append("totals do not add up")
    if _q(sum((ln.total for ln in inv.lines), Decimal(0))) != inv.items_total:
        problems.append("line totals do not add up to the items total")
    return problems


# --- corpus ------------------------------------------------------------------------------------


def generator_sha256() -> str:
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def build(out_dir: Path, n: int, seed: int) -> dict[str, Any]:
    from ledger.corpus import Corpus, Document

    rng = random.Random(seed)
    docs_dir = out_dir / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)

    documents: list[Document] = []
    feature_counts: dict[str, int] = {}
    pages_hist: dict[int, int] = {}
    failures: list[str] = []
    for i in range(n):
        inv = make_invoice(rng, i)
        pdf_path = docs_dir / f"{inv.doc_id}.pdf"
        render_pdf(inv, pdf_path)
        for problem in check_document(inv, pdf_path):
            failures.append(f"{inv.doc_id}: {problem}")
        feats = inv.features()
        for f in feats:
            feature_counts[f] = feature_counts.get(f, 0) + 1
        pages_hist[inv.n_pages] = pages_hist.get(inv.n_pages, 0) + 1
        meta = {
            "kind": "native_pdf",
            "layout": inv.layout,
            "locale": inv.locale,
            "country": inv.country,
            "date_order": inv.date_order,
            "n_pages": inv.n_pages,
            "n_lines": len(inv.lines),
            "has_po": inv.po_number is not None,
            "features": feats,
        }
        documents.append(
            Document.from_path(pdf_path, gold=inv.gold(), doc_id=inv.doc_id, meta=meta)
        )
    if failures:
        raise SystemExit(
            "gold validity check failed; nothing is usable:\n  " + "\n  ".join(failures[:40])
        )

    corpus = Corpus(name=out_dir.name, documents=documents, root=out_dir)
    problems = corpus.verify()
    if problems:
        raise SystemExit("corpus integrity check failed:\n  " + "\n  ".join(problems))
    corpus.write_manifest(out_dir / "manifest.json")

    n_absent_po = sum(1 for d in documents if d.gold.get("purchase_order_number") is None)
    summary = {
        "name": corpus.name,
        "n_documents": len(documents),
        "splits": corpus.counts(),
        "split_manifest_hash": corpus.split_manifest_hash(),
        "n_without_po": n_absent_po,
        "absent_field_fraction": round(n_absent_po / len(documents), 3) if documents else 0,
        "pages": dict(sorted(pages_hist.items())),
        "features": dict(sorted(feature_counts.items())),
        "seed": seed,
        "generator_sha256": generator_sha256(),
        "synthetic": True,
        "evidence": "native",
    }
    (out_dir / "CORPUS.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--out", type=Path, default=Path("data/corpora") / CORPUS_NAME)
    ap.add_argument("-n", type=int, default=N_DOCUMENTS, help="number of invoices")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()

    if (args.out / "manifest.json").exists():
        raise SystemExit(
            f"{args.out} already holds a corpus; the pre-registered corpus is "
            f"generated once. Use another --out to reproduce it elsewhere."
        )
    print(f"generating {args.n} native-text synthetic invoices -> {args.out}")
    summary = build(args.out, args.n, args.seed)
    print(json.dumps(summary, indent=2))
    print(
        "\nREMINDER: numbers from this corpus are labelled synthetic and are NOT real-world "
        "evidence. The generator and the extractor prompts share an author."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
