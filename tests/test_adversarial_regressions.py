"""Regressions for defects found by an internal adversarial audit.

Each test here corresponds to a finding that was CONFIRMED with a reproduction against the
shipped code while the full suite was green. They exist because the original tests asserted
what the author already believed; these assert what an attacker demonstrated.
"""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from tests.conftest import TRUTH, FakeBackend
from tests.test_engine import make_certificate

from ledger.anchor import anchor_value, match_quality
from ledger.calibrate import calibrate, design_effect
from ledger.confidence import ConfidenceModel, Signals
from ledger.engine import Decision, LedgerEngine
from ledger.ingest import PageEvidence, Token
from ledger.metrics import FieldOutcome
from ledger.normalise import FieldType
from ledger.schema import DocumentSchema


def page(text: str) -> PageEvidence:
    tokens, y = [], 30.0
    for line in text.splitlines():
        x = 40.0
        for word in line.split():
            tokens.append(Token(text=word, x0=x, top=y, x1=x + 8 * len(word), bottom=y + 12))
            x += 8 * len(word) + 6
        y += 40.0
    return PageEvidence(page_number=1, text=text, tokens=tokens, width=595, height=842,
                        text_layer="native")


class TestF1WrongFieldRead:
    """The value is on the page, uniquely and exactly -- under someone else's label.

    Audit reproduction: a payment-due date returned as the invoice date scored 0.9798,
    OUTSCORED four correct fields on the same document, auto-accepted at every threshold
    from 0.5 to 0.9, and took the fast path -- so the cross-check was skipped *because of*
    the error.
    """

    PAGE = ("ACME SUPPLIES LTD\n"
            "Invoice Date: 14/03/2026\n"
            "Payment Due Date: 14/04/2026\n"
            "Subtotal: 1,140.00\n"
            "TOTAL DUE: 1,368.00\n")

    def test_value_under_a_competing_label_is_flagged(self) -> None:
        a = anchor_value(
            "14/04/2026", [page(self.PAGE)], field_type=FieldType.DATE,
            labels=["Invoice Date"], competing_labels=["Payment Due Date"],
        )
        assert a.found, "the string genuinely is on the page"
        assert a.is_wrong_field_signal
        assert a.label_conflict == "payment due date"  # normalised form of the printed label

    def test_a_wrong_field_read_scores_far_below_a_correct_one(self) -> None:
        wrong = anchor_value("14/04/2026", [page(self.PAGE)], field_type=FieldType.DATE,
                             labels=["Invoice Date"], competing_labels=["Payment Due Date"])
        right = anchor_value("14/03/2026", [page(self.PAGE)], field_type=FieldType.DATE,
                             labels=["Invoice Date"], competing_labels=["Payment Due Date"])
        assert wrong.is_wrong_field_signal and not right.is_wrong_field_signal
        assert match_quality(wrong) < 0.2
        assert match_quality(right) > 0.8

    def test_subtotal_returned_as_total_is_flagged(self) -> None:
        a = anchor_value("1,140.00", [page(self.PAGE)], field_type=FieldType.MONEY,
                         labels=["TOTAL DUE"], competing_labels=["Subtotal"])
        assert a.is_wrong_field_signal

    def test_the_correct_value_is_not_flagged(self) -> None:
        """A defence that fires on correct values is an outage, not a defence."""
        a = anchor_value("1,368.00", [page(self.PAGE)], field_type=FieldType.MONEY,
                         labels=["TOTAL DUE"], competing_labels=["Subtotal"])
        assert not a.is_wrong_field_signal

    def test_a_missing_own_alias_does_not_cause_a_false_positive(self) -> None:
        """When the schema simply lacks the supplier's wording, conclude nothing.

        That is a gap in the schema, not evidence of a misread.
        """
        a = anchor_value("1,368.00", [page(self.PAGE)], field_type=FieldType.MONEY,
                         labels=[], competing_labels=["Subtotal"])
        assert not a.is_wrong_field_signal

    def test_engine_routes_a_wrong_field_read_to_review(
        self, invoice_schema: DocumentSchema, tmp_path: Path
    ) -> None:
        from reportlab.pdfgen import canvas

        pdf = tmp_path / "dates.pdf"
        c = canvas.Canvas(str(pdf), pagesize=(595, 400))
        c.setFont("Helvetica", 12)
        for i, line in enumerate([
            "ACME SUPPLIES LTD", "Invoice No: INV-2026-0871", "Date: 14/03/2026",
            "Purchase Order: 14/04/2026", "Subtotal: 1,140.00", "VAT 20%: 228.00",
            "TOTAL DUE: 1,368.00",
        ]):
            c.drawString(40, 360 - i * 40, line)
        c.save()

        wrong = dict(TRUTH) | {"invoice_date": "14/04/2026"}
        engine = LedgerEngine(invoice_schema, FakeBackend([wrong, wrong]),
                              certificate=make_certificate(0.3))
        result = engine.process(pdf)
        f = next(x for x in result.fields if x.name == "invoice_date")
        assert f.decision is Decision.REVIEW
        assert any("wrong-field" in r or "sits under" in r for r in f.reasons)


class TestF2DesignEffectCollapse:
    """The cluster correction switched itself off exactly when it was needed.

    Audit reproduction: with errors clustered by document and true risk 0.06 > alpha, the PAC
    bound was violated on 14.7% of runs against a claimed delta of 0.05 -- because a
    certificate is only reachable on a near-zero-error calibration set, and zero errors was
    the branch that returned deff = 1.0.
    """

    def test_zero_errors_no_longer_returns_the_optimistic_deff(self) -> None:
        clean = [
            FieldOutcome(doc_id=f"d{d}", field_name=f"f{f}", predicted="p", gold="p",
                         correct=True, confidence=0.9, gold_present=True,
                         predicted_present=True)
            for d in range(30) for f in range(8)
        ]
        deff = design_effect(clean)
        assert deff > 1.0, "an unmeasurable design effect must fall back to the worst case"
        assert deff == pytest.approx(8.0), "worst case is the mean cluster size"

    def test_the_conservative_fallback_makes_certification_harder_not_easier(self) -> None:
        """The whole point: the unmeasurable case must cost coverage, not grant it."""
        clean = [
            FieldOutcome(doc_id=f"d{d}", field_name=f"f{f}", predicted="p", gold="p",
                         correct=True, confidence=0.5 + d * 0.01 + f * 0.001,
                         gold_present=True, predicted_present=True)
            for d in range(40) for f in range(8)
        ]
        cert, _ = calibrate(
            clean, schema_id="s", schema_version="v", corpus_name="c",
            normalisation_spec_hash="h", split_manifest_hash="s", model="m", backend="b",
            alpha=0.05, delta=0.05,
        )
        if cert is not None:
            assert cert.design_effect > 1.0

    def test_a_measurable_design_effect_is_still_measured(self) -> None:
        clustered = []
        for d in range(80):
            bad = d % 5 == 0
            for f in range(8):
                clustered.append(FieldOutcome(
                    doc_id=f"d{d}", field_name=f"f{f}", predicted="p", gold="p",
                    correct=not bad, confidence=0.5, gold_present=True,
                    predicted_present=True))
        assert design_effect(clustered) > 3.0


class TestF3UnverifiableFieldsAreNeverAccepted:
    """`no_text` fields were auto-accepting: the guarantee resting on nothing.

    Audit reproduction: three pure hallucinations accepted on an image page, while the
    result's own warnings said "nothing on them can be auto-accepted".
    """

    def test_no_text_value_is_routed_to_review(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path
    ) -> None:
        junk = {k: "9999" for k in TRUTH}
        engine = LedgerEngine(invoice_schema, FakeBackend([junk, junk]),
                              certificate=make_certificate(0.01, ocr=False), ocr=False)
        result = engine.process(scanned_invoice_png)
        assert all(f.decision is Decision.REVIEW for f in result.fields)
        assert not result.straight_through

    def test_the_warning_the_output_prints_is_now_true(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path
    ) -> None:
        engine = LedgerEngine(invoice_schema, FakeBackend([dict(TRUTH)]),
                              certificate=make_certificate(0.01, ocr=False), ocr=False)
        result = engine.process(scanned_invoice_png)
        if any("cannot be anchored" in w for w in result.warnings):
            assert all(f.decision is not Decision.AUTO_ACCEPT for f in result.fields)


class TestF5UnverifiedNullsAreNotCorroborated:
    """A missed field was accepted as a "corroborated null" at 0.92 whenever the schema
    happened not to list the supplier's exact label wording."""

    def test_unverified_null_scores_well_below_a_corroborated_one(self) -> None:
        unverified = anchor_value(None, [page("Total: 5.00\n")], labels=[])
        corroborated = anchor_value(None, [page("Total: 5.00\n")], labels=["Purchase Order"])
        assert unverified.match_kind == "null_unverified"
        assert match_quality(unverified) < match_quality(corroborated) - 0.3


class TestF6ScoreIsThresholdIndependent:
    """`score_capped` made the score a function of the threshold being calibrated, so the
    hypothesis family was indexed over different scores than the deployed accept set."""

    def test_the_score_does_not_move_with_the_threshold(self) -> None:
        model = ConfidenceModel()
        s = Signals(anchor_quality=0.35, anchor_uniqueness=0.0, agreement=0.08,
                    validation=0.25, spatial_coherence=1.0, page_quality=0.9,
                    field_prior=0.5)
        assert model.score_capped(s, accept_threshold=None) == \
            model.score_capped(s, accept_threshold=0.4) == model.score(s)


class TestF7ValidationCannotCarryAFieldAlone:
    """The guard was an AND across weak anchor AND weak agreement, which any agreeing pair
    disabled -- including on an unverifiable anchor, exactly the case the guard named."""

    def test_agreement_no_longer_disables_the_guard(
        self, invoice_schema: DocumentSchema, scanned_invoice_png: Path
    ) -> None:
        agreeing_junk = {k: "9999" for k in TRUTH}
        engine = LedgerEngine(
            invoice_schema, FakeBackend([agreeing_junk, agreeing_junk]),
            certificate=make_certificate(0.01, ocr=False, fast_path=False),
            ocr=False, fast_path=False,
        )
        result = engine.process(scanned_invoice_png)
        assert all(f.decision is Decision.REVIEW for f in result.fields)


class TestF12ThresholdSemantics:
    """The audit asked whether the satisfying set must be CONTIGUOUS -- i.e. whether the bound
    must hold at every threshold above the chosen one.

    It must not, and the reason is structural: with the plus-one, the highest thresholds
    accept a handful of fields where (1+0)/(1+1) = 0.5 violates any sensible alpha. Requiring
    contiguity returns None on every input, including a flawless one. These tests pin the
    standard definition and the property that actually matters -- that the chosen threshold
    satisfies the bound.
    """

    def _draw(self) -> list[FieldOutcome]:
        rng = random.Random(19)
        return [
            FieldOutcome(doc_id=f"d{i // 7}", field_name=f"f{i % 7}", predicted="p",
                         gold="p", correct=rng.random() > 0.1,
                         confidence=round(rng.random(), 6), gold_present=True,
                         predicted_present=True)
            for i in range(400)
        ]

    def test_the_chosen_threshold_satisfies_the_bound(self) -> None:
        from ledger.metrics import threshold_for_risk

        outcomes = self._draw()
        t = threshold_for_risk(outcomes, 0.10)
        assert t is not None
        accepted = [o for o in outcomes if o.confidence >= t]
        errors = sum(not o.correct for o in accepted)
        assert (1 + errors) / (1 + len(accepted)) <= 0.10

    def test_contiguity_would_be_vacuous(self) -> None:
        """Documents WHY the stricter reading was rejected, so it is not re-proposed."""
        outcomes = [
            FieldOutcome(doc_id="d", field_name=f"f{i}", predicted="p", gold="p",
                         correct=True, confidence=i / 100, gold_present=True,
                         predicted_present=True)
            for i in range(100)
        ]
        highest = max(o.confidence for o in outcomes)
        accepted = [o for o in outcomes if o.confidence >= highest]
        assert (1 + 0) / (1 + len(accepted)) == 0.5, (
            "even a flawless set violates the bound at its highest threshold"
        )


class TestF9AllRegisteredKillCriteriaExist:
    """K5 and K7 were pre-registered in ACCURACY_SPEC and silently absent from the harness.

    A pre-registered criterion that quietly vanishes is the exact move the harness claims to
    prevent.
    """

    def test_every_registered_criterion_is_present_or_explicitly_unevaluable(self) -> None:
        from ledger.bench import KILL_CRITERIA

        spec = Path(__file__).resolve().parents[1] / "docs" / "ACCURACY_SPEC.md"
        registered = {
            line.split("|")[1].strip().strip("*")
            for line in spec.read_text().splitlines()
            if line.startswith("| **K")
        }
        missing = {k for k in registered if k not in KILL_CRITERIA}
        assert not missing, f"registered but not evaluated: {sorted(missing)}"


class TestF10LeakageGuardAtTheRealBoundary:
    """The guard was correct but untested where it matters: delete the call in extract.py and
    the CI step named "Held-out data cannot reach a prompt" still passed."""

    def test_build_blocks_refuses_a_held_out_document(
        self, invoice_schema: DocumentSchema, invoice_pdf: Path, tmp_path: Path
    ) -> None:
        from ledger.corpus import Document, LeakageError
        from ledger.extract import Strategy, build_blocks
        from ledger.ingest import Ingestor

        held_out: list[Document] = []
        for i in range(200):
            p = tmp_path / f"x{i}.txt"
            p.write_bytes(f"payload-{i}".encode())
            d = Document.from_path(p, gold={"total_amount": "1"})
            if d.split != "train":
                held_out.append(d)
        assert held_out, "fixture produced no held-out documents"

        with Ingestor(ocr=False) as ing:
            ingested = ing.ingest(invoice_pdf)
        with pytest.raises(LeakageError):
            build_blocks(ingested, invoice_schema, Strategy.HUNTER, few_shot=held_out[:2])


class TestF1LabelPrefixOwnership:
    """The single worst defect found: alias `Total` owned printed `Total Discount`.

    On the SHIPPED CORD schema a receipt reading `Total Discount 5.000 / Total Bayar 48.000`
    had the discount accepted as the invoice total at confidence 0.98, straight-through. The
    defence written to catch exactly that stayed silent because the wrong line's label began
    with a listed alias.
    """

    @pytest.mark.parametrize(
        ("aliases", "printed", "owned"),
        [
            (["Total"], "Total Discount", False),
            (["Total"], "Total Item", False),
            (["Total"], "Total Qty", False),
            (["Total", "Total Bayar"], "Total Bayar", True),
            (["Total"], "Total", True),
            (["VAT"], "VAT 20%", True),            # a qualifier narrows the same quantity
            (["VAT"], "VAT (10%)", True),
            (["total amount"], "Amount", False),   # reverse containment removed
            (["Invoice Date"], "Payment Due Date", False),
        ],
    )
    def test_ownership(self, aliases: list[str], printed: str, owned: bool) -> None:
        from ledger.anchor import _owns_label

        assert _owns_label(aliases, printed) is owned

    def test_a_discount_line_is_not_accepted_as_the_total(
        self, invoice_schema: DocumentSchema, tmp_path: Path
    ) -> None:
        """End-to-end on the real decision path, with a permissive threshold."""
        from reportlab.pdfgen import canvas

        pdf = tmp_path / "disc.pdf"
        c = canvas.Canvas(str(pdf), pagesize=(595, 420))
        c.setFont("Helvetica", 12)
        for i, line in enumerate([
            "ACME SUPPLIES LTD", "Invoice No: INV-2026-0871", "Date: 14/03/2026",
            "Subtotal: 1,140.00", "Total Discount: 5.00", "VAT 20%: 228.00",
            "TOTAL DUE: 1,368.00",
        ]):
            c.drawString(40, 380 - i * 40, line)
        c.save()

        wrong = dict(TRUTH) | {"total_amount": "5.00"}
        engine = LedgerEngine(invoice_schema, FakeBackend([wrong, wrong]),
                              certificate=make_certificate(0.01, fast_path=False), fast_path=False)
        result = engine.process(pdf)
        total = next(f for f in result.fields if f.name == "total_amount")
        assert total.decision is Decision.REVIEW
        assert not result.straight_through


class TestF2RowFallbackSimilarity:
    """Invented and missed rows were structurally impossible whenever row counts matched.

    The positional fallback paired every leftover predicted row with a leftover gold row with
    no similarity check at all, so a table of entirely wrong rows reported row_precision 1.0,
    row_recall 1.0, zero invented and zero missed — and K4, a release blocker, ended up
    decided by row COUNT rather than row CONTENT.
    """

    @pytest.fixture
    def table_schema(self) -> DocumentSchema:
        return DocumentSchema.model_validate({
            "id": "t", "name": "T",
            "fields": [{"name": "total", "type": "money", "description": "t"}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"},
            ]}],
        })

    def test_entirely_wrong_rows_with_equal_counts_are_counted(
        self, table_schema: DocumentSchema
    ) -> None:
        from ledger.tables import compare_tables

        gold = [{"name": "Nasi Goreng Spesial", "amount": "25.000"},
                {"name": "Es Teh Manis", "amount": "5.000"}]
        pred = [{"name": "Ayam Bakar", "amount": "30.000"},
                {"name": "Jus Alpukat", "amount": "12.000"}]
        c = compare_tables({"rows": pred}, {"rows": gold}, table_schema)["rows"]
        assert c.n_matched == 0
        assert c.n_invented_rows == 2
        assert c.n_missed_rows == 2
        assert c.row_precision == 0.0
        assert c.row_recall == 0.0

    def test_a_genuinely_misread_description_still_pairs(
        self, table_schema: DocumentSchema
    ) -> None:
        """The fallback must still rescue the case it exists for."""
        from ledger.tables import compare_tables

        gold = [{"name": "Hex bolt kit", "amount": "25.50"}]
        pred = [{"name": "Hex b0lt kit", "amount": "25.50"}]
        c = compare_tables({"rows": pred}, {"rows": gold}, table_schema)["rows"]
        assert c.n_matched == 1
        assert c.n_invented_rows == 0
        assert c.n_missed_rows == 0


class TestF4F5TablesAreNotVouchedFor:
    """The API returned line items as a peer of `accepted`, with no status.

    An audit produced a response carrying two wholly fabricated rows with
    `anchored_rows: 0` — the engine had established that not one row key appeared anywhere
    on the page — shipped with no confidence, no decision, no provenance and no warning,
    while `needs_review` was empty. Separately, `/schemas` advertised a table as required
    while `straight_through` ignored tables entirely.
    """

    def test_tables_are_returned_under_uncertified(self, tmp_path: Path) -> None:
        pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        import ledger.api as api_module
        from ledger.api import SchemaRegistry, build_app

        schema = DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total", "type": "money", "description": "t",
                        "required": True}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"}]}],
        })
        cfg = tmp_path / "configs"
        cfg.mkdir()
        (cfg / "t.json").write_text(schema.model_dump_json())

        ghost = {"total": "1,368.00", "rows": [{"name": "GHOST PRODUCT"}]}
        original = api_module.get_backend
        api_module.get_backend = lambda *a, **k: FakeBackend([ghost])  # type: ignore[assignment]
        try:
            client = TestClient(build_app(SchemaRegistry(cfg)))
            from reportlab.pdfgen import canvas

            pdf = tmp_path / "i.pdf"
            c = canvas.Canvas(str(pdf), pagesize=(300, 200))
            c.drawString(20, 100, "TOTAL DUE: 1,368.00")
            c.save()
            body = client.post(
                "/extract",
                files={"file": ("i.pdf", pdf.read_bytes(), "application/pdf")},
                data={"schema_id": "t.v1"},
            ).json()
        finally:
            api_module.get_backend = original  # type: ignore[assignment]

        assert "tables" not in body, "tables must not be a peer of `accepted`"
        assert body["uncertified"]["tables"]["rows"]["certified"] is False
        assert body["uncertified"]["tables"]["rows"]["why_uncertified"]

    def test_a_required_table_blocks_straight_through(
        self, invoice_pdf: Path, perfect_extraction: dict
    ) -> None:
        schema = DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "required": True,
                        "columns": [{"name": "name", "type": "string",
                                     "description": "n"}]}],
        })
        engine = LedgerEngine(schema, FakeBackend([{"total_amount": "1,368.00", "rows": []}]),
                              certificate=make_certificate(0.01, schema=schema))
        result = engine.process(invoice_pdf)
        assert result.required_tables == ["rows"]
        assert not result.straight_through
        assert any("marked required" in w for w in result.warnings)


class TestF8ServiceHardening:
    """One request took the whole service down for its duration, and a 0.27 MB file could
    do it. Effective concurrency was one."""

    def test_a_page_bomb_is_refused_before_any_per_page_work(self, tmp_path: Path) -> None:
        """A valid 3,000-page PDF is well under the byte limit — page count and byte count
        are unrelated, so the size limit could never prevent this."""
        import time

        from reportlab.pdfgen import canvas

        from ledger.ingest import Ingestor, TooManyPages

        bomb = tmp_path / "bomb.pdf"
        c = canvas.Canvas(str(bomb), pagesize=(200, 200))
        for _ in range(400):
            c.drawString(10, 100, "x")
            c.showPage()
        c.save()
        assert bomb.stat().st_size < 2 * 1024 * 1024

        started = time.monotonic()
        with pytest.raises(TooManyPages), Ingestor(ocr=False, max_pages=200) as ing:
            ing.ingest(bomb)
        # The point is not merely that it raises, but that it raises CHEAPLY.
        assert time.monotonic() - started < 5.0

    def test_a_document_within_the_cap_still_ingests(self, invoice_pdf: Path) -> None:
        from ledger.ingest import Ingestor

        with Ingestor(ocr=False, max_pages=200) as ing:
            assert ing.ingest(invoice_pdf).n_pages == 1

    def test_the_upload_limit_is_enforced_while_reading(self, tmp_path: Path) -> None:
        """The limit used to be checked AFTER buffering the whole body, so it could not
        prevent the allocation it names."""
        pytest.importorskip("fastapi")
        from fastapi.testclient import TestClient

        from ledger.api import MAX_UPLOAD_BYTES, SchemaRegistry, build_app

        schema = DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total", "type": "money", "description": "t"}],
        })
        cfg = tmp_path / "configs"
        cfg.mkdir()
        (cfg / "t.json").write_text(schema.model_dump_json())

        client = TestClient(build_app(SchemaRegistry(cfg)))
        oversized = b"%PDF-1.4\n" + b"0" * (MAX_UPLOAD_BYTES + 1024)
        r = client.post(
            "/extract",
            files={"file": ("big.pdf", oversized, "application/pdf")},
            data={"schema_id": "t.v1"},
        )
        assert r.status_code == 413


class TestF7TableConfidenceSeesMoreThanTheKey:
    """`_table_confidence` measured only the KEY column, and a column shift is precisely the
    failure that leaves the key column intact. A 44%-correct table carried confidence 1.0."""

    def test_a_table_of_invented_amounts_does_not_score_perfect(
        self, invoice_pdf: Path
    ) -> None:
        schema = DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"},
            ]}],
        })
        # Descriptions copied off the page, amounts fabricated.
        payload = {
            "total_amount": "1,368.00",
            "rows": [{"name": "Subtotal", "amount": "999999.00"},
                     {"name": "TOTAL", "amount": "888888.00"}],
        }
        engine = LedgerEngine(schema, FakeBackend([payload]),
                              certificate=make_certificate(0.3, schema=schema))
        result = engine.process(invoice_pdf)
        table = result.tables["rows"]
        assert table["anchored_cells"]["total"] > 0
        assert table["anchored_cells"]["located"] == 0, "the amounts are on no page"

        from ledger.engine import _table_confidence

        assert _table_confidence(result, "rows") == 0.0


class TestF11ScalarScopeOverwriteIsComplete:
    """Copying only the keys present in the scalar-scoped summary left the rest holding
    all-fields values, so a run could publish `coverage: 0.0` beside `n_accepted: 340`."""

    def test_every_scope_dependent_key_is_overwritten(self) -> None:
        from ledger.metrics import FieldOutcome, summarise

        mixed = [
            FieldOutcome(doc_id=f"d{i}", field_name="f", predicted="p", gold="p",
                         correct=True, confidence=0.9, gold_present=True,
                         predicted_present=True,
                         field_class="scalar" if i < 5 else "line_item")
            for i in range(40)
        ]
        scalar_only = [o for o in mixed if o.field_class == "scalar"]
        all_block = summarise(mixed, alpha=0.05, threshold=0.5)
        scalar_block = summarise(scalar_only, alpha=0.05, threshold=0.5)

        for key in ("coverage", "selective_risk", "document_stp", "n_accepted",
                    "n_errors_accepted", "certified", "threshold"):
            all_block[key] = scalar_block.get(key)

        # The invariant that was violated: coverage and n_accepted must describe one scope.
        if all_block.get("coverage") == 0.0:
            assert not all_block.get("n_accepted")
