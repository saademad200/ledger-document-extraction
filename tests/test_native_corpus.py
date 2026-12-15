"""The pre-registered native-text corpus and the ZUGFeRD held-out set
(docs/preregistration/P2-native-invoices.md).

What these tests hold the generator to: it is frozen (its SHA-256 is the pre-registered
one), byte-deterministic, and every gold value it writes is printed on the page and means the
generator's own number under the schema's normalisation. The ZUGFeRD side is checked offline:
the lock pins the commit the script pins, and the XML mapping reads the fields it claims to.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_zugferd  # noqa: E402
import make_native_corpus as mnc  # noqa: E402

from ledger.normalise import normalise  # noqa: E402

# Pre-registered in docs/preregistration/P2-native-invoices.md. Changing the generator after
# the pre-registration commit is exactly what the pre-registration forbids; this test is how
# CI notices.
PREREGISTERED_GENERATOR_SHA256 = (
    "e3f365943758b524036458d6c0aa8f54d88e18a54f2254ca66b23cd79c1dfd59"
)


def test_the_generator_is_the_preregistered_one() -> None:
    digest = hashlib.sha256((ROOT / "scripts" / "make_native_corpus.py").read_bytes())
    assert digest.hexdigest() == PREREGISTERED_GENERATOR_SHA256
    assert mnc.SEED == 20261215
    assert mnc.N_DOCUMENTS == 380


@pytest.fixture(scope="module")
def invoices() -> list[mnc.NativeInvoice]:
    rng = random.Random(7)
    return [mnc.make_invoice(rng, i) for i in range(400)]


class TestTheArithmetic:
    def test_the_page_adds_up(self, invoices: list[mnc.NativeInvoice]) -> None:
        for inv in invoices:
            assert sum((ln.total for ln in inv.lines), Decimal(0)) == inv.items_total
            assert inv.subtotal + inv.tax == inv.gross
            assert inv.gross - inv.deposit == inv.total
            assert inv.discount >= 0 and inv.deposit >= 0
            assert inv.total > 0

    def test_several_rates_means_several_rates_on_the_page(
        self, invoices: list[mnc.NativeInvoice]
    ) -> None:
        multi = [inv for inv in invoices if len(inv.net_by_rate) > 1]
        assert multi, "the feature never fired"
        for inv in multi:
            assert len({ln.rate for ln in inv.lines}) > 1

    def test_reverse_charge_only_between_two_eu_countries(
        self, invoices: list[mnc.NativeInvoice]
    ) -> None:
        for inv in (i for i in invoices if i.reverse_charge):
            assert inv.country in mnc.EU and inv.buyer_country in mnc.EU
            assert inv.country != inv.buyer_country
            assert inv.tax == 0 and len(inv.net_by_rate) == 1

    def test_after_a_payment_on_account_the_payable_line_is_the_balance(
        self, invoices: list[mnc.NativeInvoice]
    ) -> None:
        with_deposit = [inv for inv in invoices if inv.deposit]
        assert with_deposit
        for inv in with_deposit:
            assert inv.labels["payable"] not in {"Total", "Invoice total"}
            assert inv.gold()["total_amount"] == inv.money(inv.total)

    def test_many_invoices_have_no_purchase_order(
        self, invoices: list[mnc.NativeInvoice]
    ) -> None:
        # Without an absent population the false-invention rate has no denominator.
        absent = sum(1 for inv in invoices if inv.po_number is None) / len(invoices)
        assert 0.45 < absent < 0.65


@pytest.mark.parametrize("order", ["DMY", "MDY", "YMD"])
@pytest.mark.parametrize("style", [0, 1, 2])
def test_every_printed_date_reads_as_the_issue_date_under_the_schema(
    order: str, style: int
) -> None:
    # The schema reads dates day-first. A month-first `03/04/2025` would be read as 3 April
    # and the scorer would charge its own misreading to the model.
    day = date(2024, 1, 1)
    for _ in range(0, 1100, 7):
        printed = mnc.display_date(day, order, style)
        assert normalise(printed, "date", locale="en", date_order="DMY") == day, printed
        day += timedelta(days=7)


def test_the_build_is_byte_deterministic_and_its_gold_is_sound(tmp_path: Path) -> None:
    pytest.importorskip("reportlab")
    a = mnc.build(tmp_path / "a" / "native-invoices", 10, mnc.SEED)  # raises on unsound gold
    b = mnc.build(tmp_path / "b" / "native-invoices", 10, mnc.SEED)
    assert a == b
    for pdf in sorted((tmp_path / "a" / "native-invoices" / "documents").iterdir()):
        twin = tmp_path / "b" / "native-invoices" / "documents" / pdf.name
        assert pdf.read_bytes() == twin.read_bytes()
    manifest = json.loads((tmp_path / "a" / "native-invoices" / "manifest.json").read_text())
    assert all(d["meta"]["kind"] == "native_pdf" for d in manifest["documents"])


def test_an_unprinted_gold_value_fails_the_check(tmp_path: Path) -> None:
    pytest.importorskip("reportlab")
    inv = mnc.make_invoice(random.Random(3), 0)
    pdf = tmp_path / "x.pdf"
    mnc.render_pdf(inv, pdf)
    assert mnc.check_document(inv, pdf) == []
    inv.invoice_number = "NOT-ON-THE-PAGE"
    assert any("invoice_number" in p for p in mnc.check_document(inv, pdf))


def test_the_corpus_is_generated_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "native-invoices"
    out.mkdir()
    (out / "manifest.json").write_text("{}")
    monkeypatch.setattr(sys, "argv", ["make_native_corpus.py", "--out", str(out)])
    with pytest.raises(SystemExit, match="generated once"):
        mnc.main()


class TestTheHeldOutSet:
    def test_the_lock_pins_the_scripts_commit_and_every_file(self) -> None:
        lock = json.loads((ROOT / fetch_zugferd.LOCK).read_text())
        assert lock["commit"] == fetch_zugferd.COMMIT
        assert lock["licence"] == "Apache-2.0"
        assert len(lock["files"]) == 126
        for entry in lock["files"]:
            assert entry["path"].startswith(fetch_zugferd.CANDIDATE_FOLDERS)
            assert len(entry["sha256"]) == 64

    def test_zugferd_2_fields(self) -> None:
        xml = b"""<?xml version="1.0"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:rsm" xmlns:ram="urn:ram" xmlns:udt="urn:udt">
 <rsm:ExchangedDocument><ram:ID>471102</ram:ID>
  <ram:IssueDateTime><udt:DateTimeString format="102">20180305</udt:DateTimeString>
  </ram:IssueDateTime></rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction><ram:ApplicableHeaderTradeAgreement>
  <ram:SellerTradeParty><ram:Name>Lieferant GmbH</ram:Name></ram:SellerTradeParty>
  <ram:BuyerTradeParty><ram:Name>Kunden AG</ram:Name></ram:BuyerTradeParty>
  <ram:BuyerOrderReferencedDocument><ram:IssuerAssignedID>PO-7</ram:IssuerAssignedID>
  </ram:BuyerOrderReferencedDocument></ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeSettlement>
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    <ram:TaxBasisTotalAmount>100.00</ram:TaxBasisTotalAmount>
    <ram:TaxTotalAmount currencyID="EUR">19.00</ram:TaxTotalAmount>
    <ram:GrandTotalAmount>119.00</ram:GrandTotalAmount>
    <ram:TotalPrepaidAmount>50.00</ram:TotalPrepaidAmount>
    <ram:DuePayableAmount>69.00</ram:DuePayableAmount>
   </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>"""
        gold, key = fetch_zugferd.gold_from_xml(xml)
        assert gold == {
            "invoice_number": "471102",
            "invoice_date": "2018-03-05",
            "supplier_name": "Lieferant GmbH",  # the seller, never the buyer
            "subtotal": "100.00",
            "tax_amount": "19.00",
            "total_amount": "69.00",  # the final amount payable, after the prepayment
            "purchase_order_number": "PO-7",
        }
        assert key == ("471102", "119.00", "Lieferant GmbH")

    def test_zugferd_1_fields_and_an_absent_purchase_order(self) -> None:
        xml = b"""<?xml version="1.0"?>
<rsm:CrossIndustryDocument xmlns:rsm="urn:rsm" xmlns:ram="urn:ram" xmlns:udt="urn:udt">
 <rsm:HeaderExchangedDocument><ram:ID>RE-1</ram:ID>
  <ram:IssueDateTime><udt:DateTimeString format="102">20131122</udt:DateTimeString>
  </ram:IssueDateTime></rsm:HeaderExchangedDocument>
 <rsm:SpecifiedSupplyChainTradeTransaction><ram:ApplicableSupplyChainTradeAgreement>
  <ram:SellerTradeParty><ram:Name>Muster GmbH</ram:Name></ram:SellerTradeParty>
 </ram:ApplicableSupplyChainTradeAgreement><ram:ApplicableSupplyChainTradeSettlement>
  <ram:SpecifiedTradeSettlementMonetarySummation>
   <ram:TaxBasisTotalAmount>10.00</ram:TaxBasisTotalAmount>
   <ram:TaxTotalAmount>1.90</ram:TaxTotalAmount>
   <ram:GrandTotalAmount>11.90</ram:GrandTotalAmount>
  </ram:SpecifiedTradeSettlementMonetarySummation>
 </ram:ApplicableSupplyChainTradeSettlement></rsm:SpecifiedSupplyChainTradeTransaction>
</rsm:CrossIndustryDocument>"""
        gold, _ = fetch_zugferd.gold_from_xml(xml)
        assert gold["invoice_number"] == "RE-1"
        assert gold["invoice_date"] == "2013-11-22"
        assert gold["total_amount"] == "11.90"  # no due amount: the grand total is payable
        assert gold["purchase_order_number"] is None
