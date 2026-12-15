"""Shadow Audit -- label-free, no model calls.

The load-bearing property: every finding is deterministic against the page and needs no model
call and no ground truth, so these tests build synthetic pages and assert the verdict for each
category directly. If any of these regress, the report tells a prospect something false about
their incumbent's output -- the one thing this product cannot do.
"""

from __future__ import annotations

from decimal import Decimal

from ledger.ingest import IngestResult, PageEvidence, Token
from ledger.schema import DocumentSchema
from ledger.shadow_audit import (
    audit_document,
    audit_incumbent,
    render_markdown,
)

PAGE_TEXT = (
    "ACME SUPPLIES LTD\n"
    "Invoice INV-2026-0871\n"
    "Date: 03/02/2026\n"
    "Subtotal: 1,140.00\n"
    "VAT 20%: 228.00\n"
    "TOTAL DUE: 1,368.00\n"
)


def _page(text: str = PAGE_TEXT) -> PageEvidence:
    tokens = []
    y = 30.0
    for line in text.splitlines():
        x = 40.0
        for word in line.split():
            tokens.append(Token(text=word, x0=x, top=y, x1=x + 8 * len(word), bottom=y + 12))
            x += 8 * len(word) + 6
        y += 40.0
    return PageEvidence(page_number=1, text=text, tokens=tokens,
                        width=595, height=842, text_layer="native")


def _ingested(text: str = PAGE_TEXT) -> IngestResult:
    from pathlib import Path
    return IngestResult(doc_hash="h", path=Path("x.pdf"), pages=[_page(text)], kind="pdf")


def _schema() -> DocumentSchema:
    return DocumentSchema.model_validate({
        "id": "inv.v1", "name": "Invoice", "description": "test",
        "fields": [
            {"name": "invoice_number", "type": "string", "description": "n",
             "aliases": ["Invoice"]},
            {"name": "total_amount", "type": "money", "description": "t",
             "aliases": ["TOTAL DUE"]},
            {"name": "subtotal", "type": "money", "description": "s", "aliases": ["Subtotal"]},
            {"name": "tax_amount", "type": "money", "description": "x", "aliases": ["VAT"]},
        ],
        "rules": [
            {"name": "totals_add_up", "kind": "sum",
             "fields": ["subtotal", "tax_amount"], "target": "total_amount",
             "tolerance": 0.02, "severity": "error"},
        ],
    })


def _verdict(posted: dict, ingested: IngestResult | None = None) -> dict[str, str]:
    findings = audit_document(ingested or _ingested(), posted, _schema(), doc_id="d")
    return {f.field_name: f.verdict for f in findings.findings}


class TestVerdicts:
    def test_a_value_on_the_page_under_its_own_label_is_anchored(self) -> None:
        v = _verdict({"total_amount": "1,368.00", "invoice_number": "INV-2026-0871"})
        assert v["total_amount"] == "anchored"
        assert v["invoice_number"] == "anchored"

    def test_a_value_on_no_page_is_invented(self) -> None:
        """The headline finding: the incumbent posted a total that appears nowhere."""
        v = _verdict({"total_amount": "9,999.00"})
        assert v["total_amount"] == "invented"

    def test_a_value_under_a_different_fields_label_is_contradicted(self) -> None:
        """The subtotal (1,140.00) posted as the total. It IS on the page -- under the
        Subtotal label -- so it is a misplacement, not an invention."""
        v = _verdict({"total_amount": "1,140.00"})
        assert v["total_amount"] == "contradicted"

    def test_no_readable_text_is_unverifiable_not_invented(self) -> None:
        """Declining to judge a page we could not read is the same discipline the engine uses:
        'we could not check' must never be scored as 'we caught a fabrication'."""
        from pathlib import Path
        blank = IngestResult(doc_hash="h", path=Path("x.png"),
                             pages=[PageEvidence(page_number=1, text="", text_layer="none")],
                             kind="image")
        v = _verdict({"total_amount": "1,368.00"}, blank)
        assert v["total_amount"] == "unverifiable"

    def test_arithmetic_that_does_not_reconcile_is_a_validation_failure(self) -> None:
        findings = audit_document(
            _ingested(),
            {"subtotal": "1,140.00", "tax_amount": "228.00", "total_amount": "1,368.00",
             # override the page: post a total that breaks the sum
             },
            _schema(), doc_id="d",
        )
        verdicts = [f.verdict for f in findings.findings]
        assert "validation_failure" not in verdicts  # this record DOES reconcile

        bad = audit_document(
            _ingested(),
            {"subtotal": "1,140.00", "tax_amount": "228.00", "total_amount": "1,999.00"},
            _schema(), doc_id="d",
        )
        assert any(f.verdict == "validation_failure" for f in bad.findings)


class TestExposureAggregation:
    def test_dollar_exposure_sums_money_on_invented_and_misplaced_fields(self) -> None:
        docs = [
            (_ingested(), {"total_amount": "9,999.00"}),      # invented, $9,999
            (_ingested(), {"total_amount": "1,140.00"}),      # contradicted, $1,140
            (_ingested(), {"total_amount": "1,368.00"}),      # anchored, $0 exposure
        ]
        report = audit_incumbent(docs, _schema(), corpus_name="test")
        assert report.n_documents == 3
        assert report.verdict_counts.get("invented") == 1
        assert report.verdict_counts.get("contradicted") == 1
        assert report.verdict_counts.get("anchored") == 1
        assert report.dollar_exposure == Decimal("11139.00")
        assert report.n_docs_with_exposure == 2
        assert 0.0 < report.exposure_rate <= 1.0

    def test_report_states_it_is_an_estimate_not_a_bound(self) -> None:
        report = audit_incumbent([(_ingested(), {"total_amount": "9,999.00"})],
                                 _schema(), corpus_name="test")
        d = report.as_dict()
        assert "not a certified accuracy bound" in d["disclaimer"]
        md = render_markdown(report)
        assert "not a certified accuracy number" in md
        assert "Invented" in md

    def test_absent_incumbent_values_are_not_exposure(self) -> None:
        """The incumbent posting nothing for a field is not a fabrication."""
        report = audit_incumbent([(_ingested(), {"total_amount": None, "subtotal": ""})],
                                 _schema(), corpus_name="test")
        assert report.dollar_exposure == Decimal(0)
        assert report.verdict_counts.get("invented", 0) == 0


class TestInventionRequiresNativeText:
    """The load-bearing honesty gate: on an OCR'd scan, a value that fails to anchor may be an
    OCR misread, not a fabrication. Calling it 'invented' would tell a prospect they faked a
    value that is really on the page. Proven necessary: on real degraded photos, gold values
    (which ARE on the page) fail to anchor at ~30% under OCR."""

    def _ingested(self, text_layer: str):  # type: ignore[no-untyped-def]
        from pathlib import Path
        page = PageEvidence(page_number=1, text="Subtotal: 1,140.00\nTOTAL DUE: 1,368.00",
                            tokens=[Token(text="1,140.00", x0=40, top=30, x1=100, bottom=42),
                                    Token(text="1,368.00", x0=40, top=70, x1=100, bottom=82)],
                            width=595, height=842, text_layer=text_layer)  # type: ignore[arg-type]
        return IngestResult(doc_hash="h", path=Path("x"), pages=[page], kind="image")

    def test_native_text_gives_a_confident_invented_verdict(self) -> None:
        v = {f.field_name: f.verdict for f in audit_document(
            self._ingested("native"), {"total_amount": "9,999.00"}, _schema()).findings}
        assert v["total_amount"] == "invented"

    def test_ocr_scan_downgrades_invented_to_unverifiable(self) -> None:
        v = {f.field_name: f.verdict for f in audit_document(
            self._ingested("ocr"), {"total_amount": "9,999.00"}, _schema()).findings}
        assert v["total_amount"] == "unverifiable"

    def test_contradiction_is_trusted_even_on_ocr(self) -> None:
        """A positive match under the wrong label is robust to OCR noise in a way absence is
        not, so contradiction is not gated on native text."""
        v = {f.field_name: f.verdict for f in audit_document(
            self._ingested("ocr"), {"total_amount": "1,140.00"}, _schema()).findings}
        assert v["total_amount"] == "contradicted"


class TestAdversarialFixes:
    """Fixes from the adversarial review of the Shadow Audit (F1 dollar double-count, F2 crash
    on a malformed record)."""

    def test_dollar_exposure_does_not_double_count_overlapping_money_on_one_doc(self) -> None:
        """F1: subtotal + tax + total on ONE receipt are overlapping views of the same
        transaction. The reported money-at-risk must be the largest exposed value on that
        document, not their sum."""
        page = _ingested()  # page shows subtotal 1,140 / total 1,368
        posted = {"total_amount": "9,999.00", "subtotal": "8,888.00", "tax_amount": "7,777.00"}
        # all three are on no page -> invented, all money
        report = audit_incumbent([(page, posted)], _schema(), corpus_name="t")
        assert report.verdict_counts.get("invented") == 3
        # honest exposure = the single largest (9,999), NOT 9,999+8,888+7,777 = 26,664
        assert report.dollar_exposure == Decimal("9999.00")

    def test_exposure_sums_the_per_document_max_across_docs(self) -> None:
        docs = [
            (_ingested(), {"total_amount": "9,999.00", "subtotal": "8,888.00"}),  # max 9,999
            (_ingested(), {"total_amount": "5,000.00"}),                          # 5,000
        ]
        report = audit_incumbent(docs, _schema(), corpus_name="t")
        assert report.dollar_exposure == Decimal("14999.00")

    def test_a_non_dict_incumbent_record_is_skipped_not_crashed(self) -> None:
        """F2: a prospect dump with a list / bare string / null for a doc must not abort the
        whole batch."""
        for bad in ([("total_amount", "1")], "just a string", 42):
            findings = audit_document(_ingested(), bad, _schema(), doc_id="d")  # type: ignore[arg-type]
            assert len(findings.findings) == 1
            assert findings.findings[0].verdict == "unverifiable"
            assert "not a field map" in findings.findings[0].detail

    def test_a_null_record_in_a_batch_does_not_abort_the_rest(self) -> None:
        docs = [
            (_ingested(), None),                                # bad record
            (_ingested(), {"total_amount": "9,999.00"}),        # good, invented
        ]
        report = audit_incumbent(docs, _schema(), corpus_name="t")  # type: ignore[list-item]
        assert report.n_documents == 2
        assert report.verdict_counts.get("invented") == 1  # the good doc still audited
        assert report.dollar_exposure == Decimal("9999.00")


class TestResumableAggregation:
    """N3: a 10k-document audit must survive a crash and one bad file. The findings serialize
    per document and aggregate identically whether freshly computed or replayed."""

    def test_document_findings_round_trip(self) -> None:
        from ledger.shadow_audit import DocumentFindings
        df = audit_document(_ingested(), {"total_amount": "9,999.00"}, _schema(), doc_id="d1")
        restored = DocumentFindings.from_dict(df.as_dict())
        assert restored.doc_id == df.doc_id
        assert restored.had_readable_text == df.had_readable_text
        assert [f.verdict for f in restored.findings] == [f.verdict for f in df.findings]
        assert restored.findings[0].dollar_exposure == df.findings[0].dollar_exposure

    def test_aggregate_exposure_matches_audit_incumbent(self) -> None:
        from ledger.shadow_audit import aggregate_exposure
        docs = [
            (_ingested(), {"total_amount": "9,999.00"}),
            (_ingested(), {"total_amount": "1,140.00"}),
        ]
        direct = audit_incumbent(docs, _schema(), corpus_name="t")
        via = aggregate_exposure(
            [audit_document(i, p, _schema()) for i, p in docs], _schema(), corpus_name="t")
        assert via.as_dict()["verdict_counts"] == direct.as_dict()["verdict_counts"]
        assert via.dollar_exposure == direct.dollar_exposure

    def test_aggregate_from_replayed_checkpoint_is_identical(self) -> None:
        """Serialize -> deserialize -> aggregate must equal aggregating the live objects, so
        --resume produces the same report as an uninterrupted run."""
        from ledger.shadow_audit import DocumentFindings, aggregate_exposure
        docs = [
            (_ingested(), {"total_amount": "9,999.00", "subtotal": "8,888.00"}),
            (_ingested(), {"total_amount": "1,140.00"}),
        ]
        live = [audit_document(i, p, _schema()) for i, p in docs]
        replayed = [DocumentFindings.from_dict(df.as_dict()) for df in live]
        a = aggregate_exposure(live, _schema(), corpus_name="t").as_dict()
        b = aggregate_exposure(replayed, _schema(), corpus_name="t").as_dict()
        assert a["verdict_counts"] == b["verdict_counts"]
        assert a["dollar_exposure"] == b["dollar_exposure"]
        assert a["exposure_rate"] == b["exposure_rate"]
