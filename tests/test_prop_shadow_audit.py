"""Property tests for `ledger.shadow_audit` -- the number a prospect will check by hand.

The exposure report's dollar figure is the headline of the go-to-market wedge, and it is
falsifiable with one invoice: if it ever exceeds the largest single money value on a document
the prospect knows to be wrong once, the whole audit reads as inflated. Two invariants carry
that promise and are checked here across generated batches:

* per document, exposure is the LARGEST exposed money field, never a sum (D-adversarial F1);
* aggregating replayed (checkpointed, JSON round-tripped) findings gives the same report as
  aggregating the live ones -- a resumed 10k-document run must not drift from a fresh one.

Plus the verdict-level invariants `audit_document` owes the engine: a value printed under its
own label is never invented, a non-money field never carries dollars, and a record that is not
a field map is recorded, not raised.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from hypothesis import given, note
from hypothesis import strategies as st

from ledger.ingest import IngestResult, PageEvidence, Token
from ledger.normalise import FieldType, normalise
from ledger.schema import DocumentSchema
from ledger.shadow_audit import (
    DocumentFindings,
    ExposureReport,
    FieldFinding,
    Verdict,
    aggregate_exposure,
    audit_document,
    render_markdown,
)

VERDICTS: list[Verdict] = ["invented", "contradicted", "validation_failure", "unverifiable",
                           "anchored"]

SCHEMA = DocumentSchema.model_validate({
    "id": "inv.v1", "name": "Invoice", "description": "test",
    "fields": [
        {"name": "invoice_number", "type": "string", "description": "n",
         "aliases": ["Invoice"]},
        {"name": "supplier_name", "type": "string", "description": "who"},
        {"name": "total_amount", "type": "money", "description": "t", "aliases": ["TOTAL DUE"]},
        {"name": "subtotal", "type": "money", "description": "s", "aliases": ["Subtotal"]},
        {"name": "tax_amount", "type": "money", "description": "x", "aliases": ["VAT"]},
    ],
    "rules": [
        {"name": "totals_add_up", "kind": "sum",
         "fields": ["subtotal", "tax_amount"], "target": "total_amount",
         "tolerance": 0.02, "severity": "error"},
    ],
})

MONEY_FIELDS = ["total_amount", "subtotal", "tax_amount"]


def _page(text: str) -> PageEvidence:
    tokens = []
    y = 30.0
    for line in text.splitlines():
        x = 40.0
        for w in line.split():
            tokens.append(Token(text=w, x0=x, top=y, x1=x + 8 * len(w), bottom=y + 12))
            x += 8 * len(w) + 6
        y += 40.0
    return PageEvidence(page_number=1, text=text, tokens=tokens, width=595, height=842,
                        text_layer="native")


def _ingested(text: str, *, native: bool = True) -> IngestResult:
    page = _page(text)
    if not native:
        page.text_layer = "ocr"
    return IngestResult(doc_hash="h", path=Path("x.pdf"), pages=[page], kind="pdf")


def _en(cents: int) -> str:
    whole, frac = divmod(cents, 100)
    return f"{whole:,}.{frac:02d}"


# --- strategies over findings (no ingestion needed) --------------------------------------

money = st.integers(min_value=0, max_value=10**9).map(lambda c: Decimal(c) / 100)
json_value = st.one_of(st.none(), st.text(max_size=12), st.integers(-10**6, 10**6),
                       st.floats(allow_nan=False, allow_infinity=False, width=32))


@st.composite
def findings(draw: st.DrawFn, doc_id: str) -> FieldFinding:
    verdict = draw(st.sampled_from(VERDICTS))
    is_money = draw(st.booleans())
    exposure = draw(money) if (is_money and verdict in {"invented", "contradicted"}) else Decimal(0)
    return FieldFinding(
        doc_id=doc_id,
        field_name=draw(st.sampled_from(MONEY_FIELDS if is_money else ["invoice_number", "x"])),
        posted_value=draw(json_value),
        verdict=verdict,
        page=draw(st.one_of(st.none(), st.integers(1, 5))),
        bbox=draw(st.one_of(st.none(), st.tuples(*[st.floats(0, 800, width=32)] * 4))),
        detail=draw(st.text(max_size=20)),
        dollar_exposure=exposure,
    )


@st.composite
def document_findings(draw: st.DrawFn) -> DocumentFindings:
    doc_id = draw(st.text(min_size=1, max_size=8))
    fs = draw(st.lists(findings(doc_id), max_size=8))
    return DocumentFindings(doc_id=doc_id, findings=fs, had_readable_text=draw(st.booleans()))


batches = st.lists(document_findings(), max_size=12)


class TestAggregateExposureArithmetic:
    @given(batch=batches, cap=st.integers(1, 5))
    def test_dollar_exposure_is_the_sum_of_per_document_maxima(
        self, batch: list[DocumentFindings], cap: int
    ) -> None:
        report = aggregate_exposure(batch, SCHEMA, corpus_name="c", max_examples_per_verdict=cap)
        expected = sum(
            (max((f.dollar_exposure for f in d.exposures()), default=Decimal(0)) for d in batch),
            Decimal(0),
        )
        assert report.dollar_exposure == expected
        # And therefore never more than the naive field sum, and never more than one max per doc.
        naive = sum((f.dollar_exposure for d in batch for f in d.findings), Decimal(0))
        assert report.dollar_exposure <= naive
        assert report.dollar_exposure <= sum(
            (max((f.dollar_exposure for f in d.findings), default=Decimal(0)) for d in batch),
            Decimal(0),
        )

    @given(batch=batches)
    def test_counts_reconcile(self, batch: list[DocumentFindings]) -> None:
        report = aggregate_exposure(batch, SCHEMA, corpus_name="c")
        all_findings = [f for d in batch for f in d.findings]
        assert report.n_documents == len(batch)
        assert sum(report.verdict_counts.values()) == len(all_findings)
        for v in VERDICTS:
            assert report.verdict_counts.get(v, 0) == sum(f.verdict == v for f in all_findings)
        assert report.n_fields_examined == sum(
            f.verdict != "validation_failure" for f in all_findings
        )
        assert report.n_docs_with_exposure == sum(bool(d.exposures()) for d in batch)
        assert report.n_unreadable_docs == sum(not d.had_readable_text for d in batch)
        assert 0.0 <= report.exposure_rate <= 1.0

    @given(batch=batches, cap=st.integers(0, 4))
    def test_examples_are_capped_per_verdict_and_only_ever_findings(
        self, batch: list[DocumentFindings], cap: int
    ) -> None:
        report = aggregate_exposure(batch, SCHEMA, corpus_name="c", max_examples_per_verdict=cap)
        by_verdict: dict[str, int] = {}
        for e in report.examples:
            by_verdict[e["verdict"]] = by_verdict.get(e["verdict"], 0) + 1
            assert e["verdict"] in {"invented", "contradicted", "validation_failure"}
        assert all(n <= cap for n in by_verdict.values())

    @given(batch=batches)
    def test_render_never_crashes_and_states_the_disclaimer(
        self, batch: list[DocumentFindings]
    ) -> None:
        report = aggregate_exposure(batch, SCHEMA, corpus_name="c")
        md = render_markdown(report)
        assert "not a certified accuracy number" in md
        assert str(report.n_documents) in md
        as_json = json.dumps(report.as_dict())
        assert "EXPOSURE" in as_json


class TestReplayIsIdentical:
    @given(batch=batches, cap=st.integers(1, 5))
    def test_aggregating_checkpointed_findings_equals_aggregating_live_ones(
        self, batch: list[DocumentFindings], cap: int
    ) -> None:
        """The resumable 10k-doc path: each document's findings go to disk as JSON and are
        reloaded. The report must be byte-for-byte the same as the un-checkpointed run."""
        live = aggregate_exposure(batch, SCHEMA, corpus_name="c", max_examples_per_verdict=cap)
        replayed_docs = [
            DocumentFindings.from_dict(json.loads(json.dumps(d.as_dict()))) for d in batch
        ]
        replayed = aggregate_exposure(
            replayed_docs, SCHEMA, corpus_name="c", max_examples_per_verdict=cap
        )
        note(json.dumps(live.as_dict(), default=str))
        assert replayed.as_dict() == live.as_dict()
        assert replayed.dollar_exposure == live.dollar_exposure

    @given(doc=document_findings())
    def test_document_findings_round_trip_through_json(self, doc: DocumentFindings) -> None:
        back = DocumentFindings.from_dict(json.loads(json.dumps(doc.as_dict())))
        assert back.doc_id == doc.doc_id
        assert back.had_readable_text == doc.had_readable_text
        assert [f.as_dict() for f in back.findings] == [f.as_dict() for f in doc.findings]
        assert [f.dollar_exposure for f in back.findings] == [
            f.dollar_exposure for f in doc.findings
        ]

    @given(batch=batches)
    def test_aggregation_is_order_independent_in_every_total(
        self, batch: list[DocumentFindings]
    ) -> None:
        a = aggregate_exposure(batch, SCHEMA, corpus_name="c")
        b = aggregate_exposure(list(reversed(batch)), SCHEMA, corpus_name="c")
        for attr in ("n_documents", "n_fields_examined", "verdict_counts", "dollar_exposure",
                     "n_docs_with_exposure", "n_unreadable_docs", "exposure_rate"):
            assert getattr(a, attr) == getattr(b, attr), attr


# --- audit_document against a real page --------------------------------------------------


@st.composite
def posted_records(draw: st.DrawFn) -> dict[str, Any]:
    rec: dict[str, Any] = {}
    for name in MONEY_FIELDS:
        if draw(st.booleans()):
            rec[name] = draw(st.one_of(
                st.integers(0, 10**7).map(_en),
                st.just("1,368.00"), st.just("1,140.00"), st.just("228.00"),
                st.none(), st.just(""),
            ))
    if draw(st.booleans()):
        rec["invoice_number"] = draw(st.sampled_from(["INV-2026-0871", "INV-9999", None]))
    if draw(st.booleans()):
        rec["supplier_name"] = draw(st.sampled_from(["ACME SUPPLIES LTD", "Globex", ""]))
    if draw(st.booleans()):
        rec["not_in_schema"] = draw(json_value)
    return rec


PAGE_TEXT = (
    "ACME SUPPLIES LTD\n"
    "Invoice INV-2026-0871\n"
    "Subtotal: 1,140.00\n"
    "VAT 20%: 228.00\n"
    "TOTAL DUE: 1,368.00\n"
)


class TestAuditDocumentInvariants:
    @given(posted=posted_records(), native=st.booleans())
    def test_per_finding_exposure_is_bounded_by_the_posted_amount(
        self, posted: dict[str, Any], native: bool
    ) -> None:
        """No finding can carry more dollars than the value that was posted, and a
        non-money field carries none. The report's per-document max therefore cannot exceed
        the largest single money value the incumbent posted on that document."""
        doc = audit_document(_ingested(PAGE_TEXT, native=native), posted, SCHEMA, doc_id="d")
        posted_money = [
            abs(v) for name in MONEY_FIELDS
            if isinstance(v := normalise(posted.get(name), FieldType.MONEY), Decimal)
        ]
        ceiling = max(posted_money, default=Decimal(0))
        for f in doc.findings:
            if f.field_name in MONEY_FIELDS:
                amt = normalise(f.posted_value, FieldType.MONEY)
                assert isinstance(amt, Decimal)
                assert f.dollar_exposure <= abs(amt)
            else:
                assert f.dollar_exposure == 0
            assert f.dollar_exposure <= ceiling
            if f.verdict not in {"invented", "contradicted"}:
                assert f.dollar_exposure == 0
        report = aggregate_exposure([doc], SCHEMA, corpus_name="c")
        assert report.dollar_exposure <= ceiling

    @given(posted=posted_records(), native=st.booleans())
    def test_a_value_printed_under_its_own_label_is_never_invented(
        self, posted: dict[str, Any], native: bool
    ) -> None:
        on_page = {"total_amount": "1,368.00", "subtotal": "1,140.00", "tax_amount": "228.00",
                   "invoice_number": "INV-2026-0871"}
        doc = audit_document(_ingested(PAGE_TEXT, native=native), posted, SCHEMA, doc_id="d")
        for f in doc.findings:
            if f.field_name in on_page and posted.get(f.field_name) == on_page[f.field_name]:
                assert f.verdict != "invented", f
                assert f.verdict in {"anchored", "contradicted"}

    @given(posted=posted_records())
    def test_invention_is_only_ever_claimed_on_a_native_text_layer(
        self, posted: dict[str, Any]
    ) -> None:
        """On an OCR'd scan an unmatched value is UNVERIFIABLE, never invented -- telling a
        prospect they fabricated a total when the scan was merely noisy is the confident-wrong
        failure the product exists to prevent."""
        doc = audit_document(_ingested(PAGE_TEXT, native=False), posted, SCHEMA, doc_id="d")
        assert all(f.verdict != "invented" for f in doc.findings)

    @given(posted=posted_records())
    def test_only_schema_fields_that_were_actually_posted_are_judged(
        self, posted: dict[str, Any]
    ) -> None:
        doc = audit_document(_ingested(PAGE_TEXT), posted, SCHEMA, doc_id="d")
        known = {f.name for f in SCHEMA.fields}
        for f in doc.findings:
            if f.verdict == "validation_failure":
                continue
            assert f.field_name in known
            assert posted.get(f.field_name) not in (None, "")
        judged = {f.field_name for f in doc.findings if f.verdict != "validation_failure"}
        expected = {
            k for k, v in posted.items() if k in known and v not in (None, "")
            and normalise(v) is not normalise(None)
        }
        assert judged == expected

    @given(bad=st.one_of(st.none(), st.text(), st.integers(), st.lists(st.integers()),
                         st.floats(allow_nan=False)))
    def test_a_record_that_is_not_a_field_map_is_recorded_not_raised(self, bad: Any) -> None:
        doc = audit_document(_ingested(PAGE_TEXT), bad, SCHEMA, doc_id="d")
        assert len(doc.findings) == 1
        assert doc.findings[0].verdict == "unverifiable"
        assert doc.findings[0].field_name == "<record>"
        assert doc.findings[0].dollar_exposure == 0

    @given(posted=posted_records())
    def test_audit_is_deterministic(self, posted: dict[str, Any]) -> None:
        a = audit_document(_ingested(PAGE_TEXT), posted, SCHEMA, doc_id="d")
        b = audit_document(_ingested(PAGE_TEXT), posted, SCHEMA, doc_id="d")
        assert a.as_dict() == b.as_dict()


class TestExposureReportShape:
    @given(n=st.integers(0, 50), exposed=st.integers(0, 50))
    def test_exposure_rate_is_a_fraction_of_examined_fields(self, n: int, exposed: int) -> None:
        r = ExposureReport(corpus_name="c", schema_id="s", normalisation_spec_hash="h",
                           n_fields_examined=n,
                           verdict_counts={"invented": exposed})
        if n == 0:
            assert r.exposure_rate == 0.0
        else:
            assert r.exposure_rate == exposed / n
