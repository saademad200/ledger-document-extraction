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
