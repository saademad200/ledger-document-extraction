"""Per-row validation and per-row confidence.

The thing under test is not "does arithmetic work". It is the property that made line items
uncertifiable in the first place: **a table's cells must not all carry the same confidence.**
A conformal bound is built from the order statistics of a score, and a score that takes one
value per document supplies no order statistics -- 300 cells at 0.71 are one observation
repeated 300 times, not 300 observations.

So the load-bearing tests here are the ones asserting that scores *differ between rows of the
same document*, and that a fabricated row scores below a clean one in the same table.
"""

from __future__ import annotations

import pytest

from ledger.engine import _row_confidence, _table_confidence
from ledger.schema import DocumentSchema, FieldSpec, TableSpec, ValidationRule
from ledger.validate import validate_row

PRODUCT_RULE = ValidationRule(
    name="row_math", kind="product", fields=["quantity", "unit_price"],
    target="line_total", tolerance=0.02, severity="warning",
)


def _table(*, rules: list[ValidationRule] | None = None) -> TableSpec:
    return TableSpec(
        name="line_items",
        description="rows",
        columns=[
            FieldSpec(name="description", description="what"),
            FieldSpec(name="quantity", description="how many", type="number"),
            FieldSpec(name="unit_price", description="each", type="money"),
            FieldSpec(name="line_total", description="row total", type="money"),
        ],
        row_rules=rules or [],
    )


def _schema(table: TableSpec) -> DocumentSchema:
    return DocumentSchema(
        id="t", name="t", description="t",
        fields=[FieldSpec(name="total", description="total", type="money")],
        tables=[table],
    )


class TestRowRules:
    def test_a_product_rule_passes_on_consistent_arithmetic(self) -> None:
        table = _table(rules=[PRODUCT_RULE])
        report = validate_row(
            {"description": "Bolt", "quantity": "3", "unit_price": "4.00",
             "line_total": "12.00"},
            table, _schema(table),
        )
        assert report.field_status("line_total") is True

    def test_a_product_rule_fails_when_the_row_does_not_multiply_out(self) -> None:
        table = _table(rules=[PRODUCT_RULE])
        report = validate_row(
            {"description": "Bolt", "quantity": "3", "unit_price": "4.00",
             "line_total": "15.00"},
            table, _schema(table),
        )
        assert report.field_status("line_total") is False

    def test_an_absent_operand_skips_rather_than_passes(self) -> None:
        """Skipping is not passing. A row missing its unit price has not been checked, and
        must not be able to manufacture reassurance from a rule that could not run."""
        table = _table(rules=[PRODUCT_RULE])
        report = validate_row(
            {"description": "Bolt", "quantity": "3", "unit_price": None,
             "line_total": "15.00"},
            table, _schema(table),
        )
        assert {o.status for o in report.outcomes if o.rule_name == "row_math"} == {
            "skipped"
        }

    def test_row_rules_may_not_reference_columns_the_table_lacks(self) -> None:
        """A typo'd column name in a row rule would otherwise skip forever and look clean."""
        with pytest.raises(ValueError, match="unknown columns"):
            TableSpec(
                name="li", description="d",
                columns=[FieldSpec(name="a", description="a")],
                row_rules=[ValidationRule(name="r", kind="product", fields=["a", "nope"],
                                          target="a")],
            )

    def test_row_rules_run_against_columns_not_document_fields(self) -> None:
        """Regression: rule evaluation used to take a DocumentSchema and look operands up in
        `schema.fields`, which silently made every row rule reference nothing."""
        table = _table(rules=[PRODUCT_RULE])
        schema = _schema(table)
        assert "quantity" not in {f.name for f in schema.fields}
        report = validate_row(
            {"description": "x", "quantity": "2", "unit_price": "5", "line_total": "10"},
            table, schema,
        )
        assert report.field_status("line_total") is True


class TestPerRowConfidenceDiscriminates:
    """The property that makes certification of line items possible at all."""

    def test_two_rows_of_the_same_table_can_score_differently(self) -> None:
        clean = _row_confidence(
            {"key_anchored": True, "cells_located": 3, "cells_total": 3,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        )
        shaky = _row_confidence(
            {"key_anchored": True, "cells_located": 1, "cells_total": 3,
             "mapper_corroborated": False, "rules_ok": None},
            row_count_agrees=True,
        )
        assert clean != shaky
        assert clean > shaky

    def test_an_unanchored_key_scores_far_below_any_accept_threshold(self) -> None:
        """A row whose description appears nowhere on the page is an invented row."""
        invented = _row_confidence(
            {"key_anchored": False, "cells_located": 2, "cells_total": 2,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        )
        assert invented < 0.2

    def test_a_row_whose_values_anchor_nowhere_scores_zero_not_a_floor(self) -> None:
        """Smoothing is for breaking ties among rows with SOME support. A row where nothing
        anchored is not a small sample needing a prior -- it is a fabricated row. An earlier
        symmetric-smoothing version lifted exactly this case to 0.40."""
        assert _row_confidence(
            {"key_anchored": True, "cells_located": 0, "cells_total": 2,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        ) == 0.0

    def test_smoothing_separates_a_one_cell_row_from_a_nine_cell_row(self) -> None:
        """Unsmoothed, 1-of-1 and 9-of-9 both score 1.0 and tie. Ties are what a conformal
        bound cannot use."""
        thin = _row_confidence(
            {"key_anchored": True, "cells_located": 1, "cells_total": 1,
             "mapper_corroborated": None, "rules_ok": None},
            row_count_agrees=None,
        )
        thick = _row_confidence(
            {"key_anchored": True, "cells_located": 9, "cells_total": 9,
             "mapper_corroborated": None, "rules_ok": None},
            row_count_agrees=None,
        )
        assert thin < thick

    def test_a_failing_row_rule_pulls_that_row_down_and_leaves_others_alone(self) -> None:
        base = {"key_anchored": True, "cells_located": 3, "cells_total": 3,
                "mapper_corroborated": True}
        assert (_row_confidence({**base, "rules_ok": False}, row_count_agrees=True)
                < _row_confidence({**base, "rules_ok": True}, row_count_agrees=True))

    def test_independent_failures_compound_rather_than_taking_a_max(self) -> None:
        base = {"key_anchored": True, "cells_located": 3, "cells_total": 3}
        both_bad = _row_confidence(
            {**base, "mapper_corroborated": False, "rules_ok": False}, row_count_agrees=True)
        one_bad = _row_confidence(
            {**base, "mapper_corroborated": False, "rules_ok": True}, row_count_agrees=True)
        assert both_bad < one_bad


class _FakeResult:
    """Only `_table_confidence` reads `.tables`, so a whole DocumentResult is overkill."""

    def __init__(self, tables: dict[str, dict[str, object]]) -> None:
        self.tables = tables


class TestTableConfidenceTakesTheWorstRow:
    def test_one_fabricated_row_drags_the_table_down(self) -> None:
        """Averaging would let nine clean rows carry a fabricated tenth over the accept
        threshold -- and the fabricated row is the entire reason this product exists."""

        assert _table_confidence(
            _FakeResult({"li": {"n_rows": 10, "row_confidence": [0.95] * 9 + [0.05]}}),
            "li",
        ) == pytest.approx(0.05)

    def test_an_empty_table_is_not_confident(self) -> None:
        assert _table_confidence(
            _FakeResult({"li": {"n_rows": 0, "row_confidence": []}}), "li"
        ) == 0.0


class TestTheTableCertificateIsEnforced:
    """A certificate that is produced but never consulted is half a feature."""

    @staticmethod
    def _schema() -> DocumentSchema:
        return DocumentSchema.model_validate({
            "id": "t.v1", "name": "T",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "required": True, "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"},
            ]}],
        })

    @classmethod
    def _table_certificate(cls, threshold: float = 0.3):  # type: ignore[no-untyped-def]
        from tests.test_engine import make_certificate

        cert = make_certificate(threshold, schema=cls._schema())
        cert.scope = "line_item_rows"
        return cert

    @staticmethod
    def _run(invoice_pdf, table_certificate):  # type: ignore[no-untyped-def]
        from tests.conftest import FakeBackend
        from tests.test_engine import make_certificate

        from ledger.engine import LedgerEngine

        schema = TestTheTableCertificateIsEnforced._schema()
        payload = {
            "total_amount": "1,368.00",
            "rows": [{"name": "Subtotal", "amount": "999999.00"},
                     {"name": "TOTAL", "amount": "888888.00"}],
        }
        engine = LedgerEngine(
            schema, FakeBackend([payload]),
            certificate=make_certificate(0.3, schema=schema),
            table_certificate=table_certificate,
        )
        return engine.process(invoice_pdf)

    def test_without_a_table_certificate_no_row_auto_accepts(self, invoice_pdf) -> None:  # type: ignore[no-untyped-def]
        """The rule scalars already live under, now applied to rows: no certificate, no
        auto-accept, no exceptions."""
        result = self._run(invoice_pdf, None)
        decisions = result.tables["rows"]["row_decision"]
        assert decisions and all(d == "review" for d in decisions)

    def test_a_required_table_still_blocks_straight_through_uncertified(
        self, invoice_pdf,  # type: ignore[no-untyped-def]
    ) -> None:
        """Behaviour must be exactly what it was before line items became certifiable."""
        result = self._run(invoice_pdf, None)
        assert result.required_tables == ["rows"]
        assert result.straight_through is False

    def test_a_certificate_does_not_rescue_rows_that_anchor_nowhere(
        self, invoice_pdf,  # type: ignore[no-untyped-def]
    ) -> None:
        """The amounts in this fixture are on no page, so the rows score 0.0. Issuing a
        table certificate must not launder them into acceptance -- the certificate supplies a
        threshold, not a verdict."""
        result = self._run(invoice_pdf, self._table_certificate())
        assert result.tables["rows"]["row_confidence"] == [0.0, 0.0]
        assert all(d == "review" for d in result.tables["rows"]["row_decision"])
        assert result.required_tables == ["rows"], "a required table with review rows blocks"
        assert result.straight_through is False

    def test_the_table_payload_cites_the_certificate_that_decided_it(
        self, invoice_pdf,  # type: ignore[no-untyped-def]
    ) -> None:
        """Every accept/reject decision must be reconstructible later."""
        cert = self._table_certificate()
        result = self._run(invoice_pdf, cert)
        assert result.tables["rows"]["certificate_id"] == cert.certificate_id


class TestTheApiNeverLeaksAnUncertifiedRowIntoAccepted:
    """The barrier this bucket exists for: an audit once found two GHOST PRODUCT rows with
    `anchored_rows: 0` shipped as peers of accepted fields. Certifiable line items must not
    reopen that hole."""

    @staticmethod
    def _payload(tmp_path, invoice_pdf, monkeypatch, with_table_certificate: bool):  # type: ignore[no-untyped-def]
        """Goes through SchemaRegistry rather than injecting an engine, because the loader
        is part of what is under test: a line-item certificate the registry cannot read is a
        certificate the service can never apply."""
        import json

        from fastapi.testclient import TestClient
        from tests.conftest import FakeBackend
        from tests.test_engine import make_certificate, publish_test_certificate

        from ledger.api import SchemaRegistry, build_app

        config_dir = tmp_path / "configs"
        config_dir.mkdir()
        schema_doc = {
            "id": "t.v1", "name": "T", "description": "t",
            "fields": [{"name": "total_amount", "type": "money", "description": "t",
                        "required": True, "aliases": ["TOTAL DUE"]}],
            "tables": [{"name": "rows", "description": "r", "columns": [
                {"name": "name", "type": "string", "description": "n"},
                {"name": "amount", "type": "money", "description": "a"},
            ]}],
        }
        (config_dir / "t.json").write_text(json.dumps(schema_doc))

        cert_dir = tmp_path / "certs"
        cert_dir.mkdir()
        schema = DocumentSchema.model_validate(schema_doc)
        publish_test_certificate(cert_dir, 0.3, schema=schema)
        if with_table_certificate:
            tcert = make_certificate(0.3, schema=schema)
            tcert.scope = "line_item_rows"
            tcert.save(cert_dir / "t.v1.line_items.json")

        registry = SchemaRegistry(config_dir, cert_dir)
        assert registry.table_certificates.get("t.v1") is not None or (
            not with_table_certificate
        ), "the registry must actually load a line-item certificate from disk"

        from ledger import api as api_module

        monkeypatch.setattr(api_module, "get_backend", lambda *a, **k: FakeBackend([
            {"total_amount": "1,368.00",
             "rows": [{"name": "GHOST PRODUCT", "amount": "999999.00"}]}
        ]))
        app = build_app(registry)
        with TestClient(app) as client, invoice_pdf.open("rb") as fh:
            resp = client.post(
                "/extract",
                files={"file": ("i.pdf", fh, "application/pdf")},
                data={"schema_id": "t.v1"},
            )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_a_ghost_row_is_absent_from_accepted_tables_even_with_a_certificate(
        self, tmp_path, invoice_pdf, monkeypatch,  # type: ignore[no-untyped-def]
    ) -> None:
        body = self._payload(tmp_path, invoice_pdf, monkeypatch, True)
        assert body["accepted_tables"] == {}, "a row anchored nowhere must never be accepted"
        review = body["uncertified"]["tables"]["rows"]["rows"]
        assert len(review) == 1
        assert "not found anywhere on the page" in review[0]["why"]

    def test_uncertified_says_so_when_no_table_certificate_exists(
        self, tmp_path, invoice_pdf, monkeypatch,  # type: ignore[no-untyped-def]
    ) -> None:
        body = self._payload(tmp_path, invoice_pdf, monkeypatch, False)
        table = body["uncertified"]["tables"]["rows"]
        assert table["certified"] is False
        assert "no line-item certificate" in table["why_uncertified"]


class TestMultiplicityAcrossTheTwoCertificates:
    """Two certifications on one calibration split is a family of two tests.

    Each is individually valid at delta for its own (disjoint) population, but
    `straight_through` needs both to hold, and the joint claim is only valid at 2*delta by
    the union bound. The correction must also be decided by whether line items are
    ATTEMPTED, never by whether they succeeded -- choosing it after seeing the outcome is
    selective inference, which invalidates the very bound it appears to protect.
    """

    @staticmethod
    def _deltas_used(monkeypatch, *, with_line_items: bool) -> list[float]:  # type: ignore[no-untyped-def]
        from ledger import bench as bench_module
        from ledger.bench import BenchRunner, SplitRun
        from ledger.metrics import FieldOutcome

        def _outcomes() -> list[FieldOutcome]:
            return [
                FieldOutcome(doc_id=f"d{i}", field_name="f", predicted="p", gold="p",
                             correct=i % 4 != 0, confidence=0.5 + i / 100,
                             gold_present=True, predicted_present=True,
                             field_class="scalar")
                for i in range(40)
            ]

        def _row_outcomes() -> list[FieldOutcome]:
            if not with_line_items:
                return []
            return [
                FieldOutcome(doc_id=f"d{i}", field_name="li[]", predicted={"x": "p"},
                             gold={"x": "p"}, correct=i % 5 != 0, confidence=0.4 + i / 200,
                             gold_present=True, predicted_present=True,
                             field_class="line_item_row")
                for i in range(40)
            ]

        runner = object.__new__(BenchRunner)
        runner.schema = _schema(_table())
        runner.alpha = 0.05
        runner.delta = 0.05
        runner.tier = "tier3_rigorous"
        runner.allow_tier1 = True
        runner.hunter_model = "m"
        runner.progress = False
        runner.backend = type("B", (), {"name": "fake"})()

        class _Corpus:
            name = "c"

            @staticmethod
            def calibration_halves():  # type: ignore[no-untyped-def]
                return [], []

            @staticmethod
            def split_manifest_hash() -> str:
                return "h"

        runner.corpus = _Corpus()

        def _fake_run_split(documents, **kwargs):  # type: ignore[no-untyped-def]
            return SplitRun(outcomes=_outcomes(), cost_usd=0.0, tokens=0, cache_hits=0,
                            n_documents=10, signals=[], labels=[],
                            evidence_mix={"native_text": 10},
                            row_outcomes=_row_outcomes())

        monkeypatch.setattr(runner, "_run_split", _fake_run_split)

        seen: list[float] = []

        def _spy(outcomes, **kwargs):  # type: ignore[no-untyped-def]
            seen.append(float(kwargs["delta"]))
            return None, []

        monkeypatch.setattr(bench_module, "calibrate", _spy)
        runner.fit_and_certify()
        return seen

    def test_one_population_uses_the_full_delta(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        assert self._deltas_used(monkeypatch, with_line_items=False) == [0.05]

    def test_two_populations_each_get_half_the_delta(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        """So the JOINT claim -- which is what straight-through rests on -- holds at 0.05."""
        deltas = self._deltas_used(monkeypatch, with_line_items=True)
        assert deltas == [0.025, 0.025]
        assert sum(deltas) == pytest.approx(0.05)


class TestStrengthNotABoolean:
    """Anchoring is scored by strength, not by a yes/no.

    Two reasons, one of which is not cosmetic. A fuzzy hit, a value found in twelve places,
    and a value sitting under a *different* column's label are all `found` and all far weaker
    evidence than an exact unique match. And a score whose mass piles onto a handful of values
    fails the tie-mass gate, which means it cannot be certified at all.
    """

    def test_the_endpoints_are_unchanged(self) -> None:
        """An exact key with every cell exactly matched must score what it always did."""
        exact = _row_confidence(
            {"key_anchored": True, "key_strength": 1.0, "cells_located": 3,
             "cells_total": 3, "cells_strength": 3.0,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        )
        assert exact == pytest.approx((3 + 0.5) / (3 + 1.0))

    def test_a_fuzzily_matched_key_lands_between_found_and_absent(self) -> None:
        base = {"cells_located": 2, "cells_total": 2, "cells_strength": 2.0,
                "mapper_corroborated": True, "rules_ok": True}
        strong = _row_confidence({**base, "key_anchored": True, "key_strength": 1.0},
                                 row_count_agrees=True)
        fuzzy = _row_confidence({**base, "key_anchored": True, "key_strength": 0.55},
                                row_count_agrees=True)
        absent = _row_confidence({**base, "key_anchored": False, "key_strength": 0.0},
                                 row_count_agrees=True)
        assert absent < fuzzy < strong

    def test_weak_cell_matches_score_below_exact_ones_at_the_same_count(self) -> None:
        """The binary count cannot tell these two rows apart at all."""
        base = {"key_anchored": True, "key_strength": 1.0, "cells_located": 3,
                "cells_total": 3, "mapper_corroborated": True, "rules_ok": True}
        assert (_row_confidence({**base, "cells_strength": 1.65}, row_count_agrees=True)
                < _row_confidence({**base, "cells_strength": 3.0}, row_count_agrees=True))

    def test_a_row_with_no_located_cells_is_still_hard_zero(self) -> None:
        """The F7 guarantee survives the change to strengths."""
        assert _row_confidence(
            {"key_anchored": True, "key_strength": 1.0, "cells_located": 0,
             "cells_total": 2, "cells_strength": 0.0,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        ) == 0.0

    def test_evidence_without_strengths_still_scores(self) -> None:
        """Evidence recorded by an older run has no strength keys; falling back to the
        boolean must not raise, and must reproduce the old number exactly."""
        assert _row_confidence(
            {"key_anchored": True, "cells_located": 3, "cells_total": 3,
             "mapper_corroborated": True, "rules_ok": True},
            row_count_agrees=True,
        ) == pytest.approx((3 + 0.5) / (3 + 1.0))


class TestLineItemsAreCalibratedAtRowGranularity:
    """A per-cell bound over cells that share one score overstates the effective sample."""

    @staticmethod
    def _comparison():  # type: ignore[no-untyped-def]
        from ledger.tables import compare_tables

        table = _table()
        schema = _schema(table)
        predicted = {"line_items": [
            {"description": "Bolt", "quantity": "2", "unit_price": "3", "line_total": "6"},
            {"description": "Nut", "quantity": "1", "unit_price": "9", "line_total": "9"},
        ]}
        gold = {"line_items": [
            {"description": "Bolt", "quantity": "2", "unit_price": "3", "line_total": "6"},
            {"description": "Nut", "quantity": "1", "unit_price": "9", "line_total": "99"},
        ]}
        return compare_tables(predicted, gold, schema)["line_items"], table, schema

    def test_one_wrong_cell_makes_the_whole_row_wrong(self) -> None:
        """All-or-nothing is the strict reading and the useful one: a row with one wrong cell
        is a wrong row, whichever cell it was."""
        from ledger.tables import table_row_outcomes

        comparison, table, schema = self._comparison()
        rows = table_row_outcomes("d", comparison, table, schema, confidence=0.9)
        assert [r.correct for r in rows] == [True, False]
        assert all(r.field_class == "line_item_row" for r in rows)

    def test_there_is_one_outcome_per_row_not_per_cell(self) -> None:
        from ledger.tables import table_field_outcomes, table_row_outcomes

        comparison, table, schema = self._comparison()
        rows = table_row_outcomes("d", comparison, table, schema, confidence=0.9)
        cells = table_field_outcomes("d", comparison, table, schema, confidence=0.9)
        assert len(rows) == 2
        assert len(cells) == 2 * len(table.columns)

    def test_a_missed_row_carries_zero_confidence(self) -> None:
        """There is no prediction to stand behind, so it must never be accepted -- but it
        stays in the denominator so coverage reflects the rows we failed to produce."""
        from ledger.tables import compare_tables, table_row_outcomes

        table = _table()
        schema = _schema(table)
        comparison = compare_tables(
            {"line_items": []},
            {"line_items": [{"description": "Bolt", "quantity": "2",
                             "unit_price": "3", "line_total": "6"}]},
            schema,
        )["line_items"]
        rows = table_row_outcomes("d", comparison, table, schema, confidence=0.99)
        assert len(rows) == 1
        assert rows[0].confidence == 0.0
        assert rows[0].correct is False
        assert rows[0].predicted_present is False

    def test_an_invented_row_is_wrong_and_flagged_as_absent_gold(self) -> None:
        from ledger.tables import compare_tables, table_row_outcomes

        table = _table()
        schema = _schema(table)
        comparison = compare_tables(
            {"line_items": [{"description": "GHOST", "quantity": "1",
                             "unit_price": "1", "line_total": "1"}]},
            {"line_items": []},
            schema,
        )["line_items"]
        rows = table_row_outcomes("d", comparison, table, schema, confidence=0.99,
                                  row_confidences={0: 0.4})
        assert rows[0].correct is False
        assert rows[0].gold_present is False
        assert rows[0].confidence == 0.4


class TestTheLineItemBlockPublishesNumbersNotNulls:
    """A metric key typo does not raise -- `dict.get` returns None and the report renders
    'n/a' beside a real result. This has now happened twice in this codebase, so the key
    names are asserted against `summarise`'s actual output rather than trusted."""

    def test_every_key_the_line_item_block_reads_exists_in_summarise(self) -> None:
        from ledger.metrics import FieldOutcome, summarise

        outcomes = [
            FieldOutcome(doc_id=f"d{i}", field_name="li[]", predicted={"a": 1},
                         gold={"a": 1}, correct=i % 3 != 0, confidence=0.5 + i / 100,
                         gold_present=True, predicted_present=True,
                         field_class="line_item_row")
            for i in range(20)
        ]
        produced = summarise(outcomes, alpha=0.05, threshold=0.6)

        # Exactly the keys `BenchRunner.run` reads out of a summarise() result for the
        # line-item block. If one is renamed, this fails instead of publishing "n/a".
        for key in ("field_exact_match", "coverage", "selective_risk", "n_accepted",
                    "n_errors_accepted", "false_invention_rate"):
            assert key in produced, f"summarise() no longer produces {key!r}"
            assert produced[key] is not None, f"{key!r} came back None on real data"


class TestK8CatchesWhatThePooledRateHides:
    """K4 reads a pooled invention rate, and pooling a passing population with a failing one
    produces a passing number. On CORD: scalar 1.4%, line items 5.5%, pooled 3.4% — clearing
    a 5% bound that one of its two halves plainly fails."""

    @staticmethod
    def _evaluate(by_class: dict[str, dict[str, float]], pooled: float):  # type: ignore[no-untyped-def]
        from ledger.bench import evaluate_kill_criteria

        return evaluate_kill_criteria(
            {"false_invention_rate": pooled, "false_invention_by_class": by_class},
            alpha=0.05, certified=True,
        )

    def test_k8_trips_where_k4_clears(self) -> None:
        result = self._evaluate(
            {"scalar": {"rate": 0.014, "n_absent": 214.0, "n_invented": 3.0},
             "line_item": {"rate": 0.055, "n_absent": 199.0, "n_invented": 11.0}},
            pooled=0.0339,
        )
        assert result["K4"]["tripped"] is False, "K4 stays exactly as pre-registered"
        assert result["K8"]["tripped"] is True
        assert result["K8"]["worst_class"] == "line_item"
        assert result["K8"]["release_blocker"] is True

    def test_k8_is_never_weaker_than_k4(self) -> None:
        """It reads the worst class, so it can only make release harder. That is what stops
        a per-class criterion being goalpost-moving."""
        result = self._evaluate(
            {"scalar": {"rate": 0.02, "n_absent": 100.0, "n_invented": 2.0},
             "line_item": {"rate": 0.03, "n_absent": 100.0, "n_invented": 3.0}},
            pooled=0.025,
        )
        assert result["K4"]["tripped"] is False
        assert result["K8"]["tripped"] is False
        assert result["K8"]["observed"] >= result["K4"]["observed"]

    def test_a_class_with_no_absent_fields_cannot_clear_the_criterion(self) -> None:
        """A class with nothing to measure has not passed; it was not tested. Counting it as
        0.0% would let a corpus with no absent line-item cells report a clean line-item
        invention rate."""
        result = self._evaluate(
            {"scalar": {"rate": 0.06, "n_absent": 100.0, "n_invented": 6.0},
             "line_item": {"rate": 0.0, "n_absent": 0.0, "n_invented": 0.0}},
            pooled=0.06,
        )
        assert result["K8"]["worst_class"] == "scalar"
        assert "line_item" not in result["K8"]["per_class"]

    def test_no_measurable_class_reports_not_applicable_rather_than_clear(self) -> None:
        result = self._evaluate(
            {"scalar": {"rate": 0.0, "n_absent": 0.0, "n_invented": 0.0}}, pooled=0.0
        )
        assert result["K8"]["tripped"] is False
        assert "no absent fields" in result["K8"]["observed_str"]
