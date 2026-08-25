"""Tests for line-item comparison.

The hard part of tables is not extracting them, it is deciding which predicted row
corresponds to which gold row. Both plausible answers are wrong in opposite directions:
positional matching turns one dropped row into N failures, and ignoring alignment altogether
lets a table-mangling engine score well. These pin the middle.
"""

from __future__ import annotations

from typing import Any

import pytest

from ledger.schema import DocumentSchema
from ledger.tables import compare_tables, match_rows, table_field_outcomes


@pytest.fixture
def schema() -> DocumentSchema:
    return DocumentSchema.model_validate({
        "id": "t.v1", "name": "T", "locale": "en",
        "fields": [{"name": "total", "type": "money", "description": "total"}],
        "tables": [{
            "name": "line_items", "description": "items",
            "columns": [
                {"name": "name", "type": "string", "description": "item"},
                {"name": "quantity", "type": "string", "description": "qty"},
                {"name": "line_total", "type": "money", "description": "amount"},
            ],
        }],
    })


def rows(*specs: tuple[str, str, str]) -> list[dict[str, Any]]:
    return [{"name": n, "quantity": q, "line_total": t} for n, q, t in specs]


GOLD = rows(("Steel bracket", "2", "10.00"),
            ("Hex bolt kit", "1", "25.50"),
            ("Cable loom", "3", "7.25"))


class TestRowMatching:
    def test_identical_tables_match_one_to_one(self, schema: DocumentSchema) -> None:
        matches = match_rows(GOLD, GOLD, schema.tables[0])
        assert len(matches) == 3
        assert all(m.predicted is not None and m.gold is not None for m in matches)

    def test_reordered_rows_still_match(self, schema: DocumentSchema) -> None:
        """Row order is a presentation detail; matching on the key column survives it."""
        shuffled = [GOLD[2], GOLD[0], GOLD[1]]
        matches = match_rows(shuffled, GOLD, schema.tables[0])
        assert sum(1 for m in matches if m.predicted and m.gold) == 3

    def test_one_dropped_row_costs_exactly_one_row(self, schema: DocumentSchema) -> None:
        """The failure positional matching gets wrong: it would report all three as errors."""
        predicted = [GOLD[0], GOLD[2]]
        comparison = compare_tables({"line_items": predicted}, {"line_items": GOLD}, schema)
        c = comparison["line_items"]
        assert c.n_matched == 2
        assert c.n_missed_rows == 1
        assert c.n_invented_rows == 0

    def test_an_invented_row_is_counted_as_such(self, schema: DocumentSchema) -> None:
        """The line-item form of the failure this product exists to prevent."""
        predicted = [*GOLD, {"name": "Ghost item", "quantity": "1", "line_total": "99.00"}]
        c = compare_tables({"line_items": predicted}, {"line_items": GOLD}, schema)["line_items"]
        assert c.n_matched == 3
        assert c.n_invented_rows == 1
        assert c.row_precision == pytest.approx(3 / 4)
        assert c.row_recall == pytest.approx(1.0)

    def test_a_misread_description_falls_back_to_position(
        self, schema: DocumentSchema
    ) -> None:
        """Same row, description misread -- it should still be compared, not written off."""
        predicted = rows(("Steel bracket", "2", "10.00"),
                         ("Hex b0lt kit", "1", "25.50"),
                         ("Cable loom", "3", "7.25"))
        c = compare_tables({"line_items": predicted}, {"line_items": GOLD}, schema)["line_items"]
        assert c.n_matched == 3
        assert c.n_missed_rows == 0

    def test_empty_predictions_are_all_missed_rows(self, schema: DocumentSchema) -> None:
        c = compare_tables({"line_items": []}, {"line_items": GOLD}, schema)["line_items"]
        assert c.n_missed_rows == 3
        assert c.row_recall == 0.0

    def test_row_count_mismatch_is_visible(self, schema: DocumentSchema) -> None:
        c = compare_tables({"line_items": GOLD[:2]}, {"line_items": GOLD}, schema)["line_items"]
        assert not c.row_count_exact


class TestCellScoring:
    def test_cells_are_scored_as_line_items_not_scalars(
        self, schema: DocumentSchema
    ) -> None:
        """Averaging table cells into scalar accuracy lets a table-mangling engine hide."""
        c = compare_tables({"line_items": GOLD}, {"line_items": GOLD}, schema)["line_items"]
        outcomes = table_field_outcomes("d1", c, schema.tables[0], schema, confidence=0.9)
        assert outcomes
        assert all(o.field_class == "line_item" for o in outcomes)
        assert all(o.correct for o in outcomes)

    def test_a_column_shift_is_caught(self, schema: DocumentSchema) -> None:
        """Row misalignment that arithmetic validation cannot see: the same numbers are all
        still present, just in the wrong columns."""
        shifted = rows(("Steel bracket", "10.00", "2"),
                       ("Hex bolt kit", "25.50", "1"),
                       ("Cable loom", "7.25", "3"))
        c = compare_tables({"line_items": shifted}, {"line_items": GOLD}, schema)["line_items"]
        outcomes = table_field_outcomes("d1", c, schema.tables[0], schema, confidence=0.9)
        wrong = [o for o in outcomes if not o.correct]
        assert len(wrong) >= 4, "shifted quantity/amount columns must register as errors"

    def test_cells_of_a_missed_row_count_against_recall(
        self, schema: DocumentSchema
    ) -> None:
        """Dropping unmatched rows from the denominator is how table accuracy gets inflated."""
        c = compare_tables({"line_items": GOLD[:2]}, {"line_items": GOLD}, schema)["line_items"]
        outcomes = table_field_outcomes("d1", c, schema.tables[0], schema, confidence=0.9)
        assert len(outcomes) == 3 * 3, "every gold row still contributes its cells"
        missed = [o for o in outcomes if o.gold_present and not o.predicted_present]
        assert missed

    def test_cells_of_an_invented_row_count_as_inventions(
        self, schema: DocumentSchema
    ) -> None:
        predicted = [*GOLD, {"name": "Ghost", "quantity": "1", "line_total": "99.00"}]
        c = compare_tables({"line_items": predicted}, {"line_items": GOLD}, schema)["line_items"]
        outcomes = table_field_outcomes("d1", c, schema.tables[0], schema, confidence=0.9)
        assert any(o.invented for o in outcomes)


class TestSchemaIntegration:
    def test_a_schema_with_no_tables_produces_nothing(self) -> None:
        schema = DocumentSchema.model_validate({
            "id": "x", "name": "X",
            "fields": [{"name": "a", "type": "string", "description": "a"}],
        })
        assert compare_tables({}, {}, schema) == {}

    def test_non_list_predictions_degrade_rather_than_crash(
        self, schema: DocumentSchema
    ) -> None:
        """A model returning a dict where a list was asked for must not kill the run."""
        c = compare_tables({"line_items": {"name": "x"}}, {"line_items": GOLD}, schema)
        assert c["line_items"].n_predicted_rows == 0
        assert c["line_items"].n_missed_rows == 3


class TestBenchIntegration:
    """Regression: adding table outcomes broke the bench runner's field/outcome pairing.

    `field_outcomes_from` returns table cells alongside scalar fields, so a positional zip
    against `result.fields` raised `zip() argument 2 is longer than argument 1` — and had it
    not been strict, it would have silently fed the confidence model features belonging to a
    different field.
    """

    def test_scalar_and_line_item_outcomes_are_distinguishable(
        self, schema: DocumentSchema
    ) -> None:
        c = compare_tables({"line_items": GOLD}, {"line_items": GOLD}, schema)["line_items"]
        table_outcomes = table_field_outcomes("d1", c, schema.tables[0], schema,
                                              confidence=0.9)
        assert {o.field_class for o in table_outcomes} == {"line_item"}

    def test_table_field_names_are_namespaced(self, schema: DocumentSchema) -> None:
        """`line_items[].name` cannot collide with a scalar field called `name`."""
        c = compare_tables({"line_items": GOLD}, {"line_items": GOLD}, schema)["line_items"]
        outcomes = table_field_outcomes("d1", c, schema.tables[0], schema, confidence=0.9)
        assert all(o.field_name.startswith("line_items[].") for o in outcomes)
