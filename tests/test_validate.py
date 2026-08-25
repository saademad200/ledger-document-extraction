"""Tests for the rules engine.

The theme: a rule must never manufacture reassurance it did not earn. A rule that could not
run is *skipped*, not passed; a field no rule touches is *unvalidated*, not validated; and
nothing here is ever allowed to look like proof of correctness.
"""

from __future__ import annotations

import pytest

from ledger.schema import DocumentSchema
from ledger.validate import MAX_VALIDATION_CONTRIBUTION, validate


@pytest.fixture
def schema() -> DocumentSchema:
    return DocumentSchema.model_validate({
        "id": "t.v1",
        "name": "Test",
        "locale": "en",
        "date_order": "DMY",
        "fields": [
            {"name": "subtotal", "type": "money", "description": "net"},
            {"name": "tax", "type": "money", "description": "tax"},
            {"name": "total", "type": "money", "description": "gross", "required": True},
            {"name": "issued", "type": "date", "description": "issue date"},
            {"name": "due", "type": "date", "description": "due date"},
            {"name": "ref", "type": "string", "description": "reference",
             "pattern": r"INV-\d{4}"},
            {"name": "status", "type": "enum", "description": "status",
             "enum_values": ["paid", "unpaid"]},
            {"name": "note", "type": "string", "description": "free text"},
        ],
        "rules": [
            {"name": "sums", "kind": "sum", "fields": ["subtotal", "tax"],
             "target": "total", "tolerance": 0.01},
            {"name": "dates", "kind": "date_order", "fields": ["issued", "due"]},
            {"name": "positive", "kind": "range", "fields": ["total"], "minimum": 0},
        ],
    })


class TestSumRule:
    def test_passes_when_the_arithmetic_holds(self, schema: DocumentSchema) -> None:
        report = validate({"subtotal": "1,140.00", "tax": "228.00", "total": "1,368.00"},
                          schema)
        assert report.field_status("total") is True

    def test_fails_when_it_does_not(self, schema: DocumentSchema) -> None:
        report = validate({"subtotal": "1,140.00", "tax": "228.00", "total": "1,000.00"},
                          schema)
        assert report.field_status("total") is False

    def test_a_missing_operand_SKIPS_rather_than_passes(self, schema: DocumentSchema) -> None:
        """A rule that could not run must not contribute confidence.

        Otherwise a missing value would manufacture reassurance: drop the tax field and the
        sum rule 'passes' by never running.
        """
        report = validate({"subtotal": "1,140.00", "total": "1,368.00"}, schema)
        outcomes = [o for o in report.for_field("total") if o.rule_name == "sums"]
        assert outcomes and outcomes[0].status == "skipped"

    def test_european_decimals_are_handled(self, schema: DocumentSchema) -> None:
        report = validate({"subtotal": "1.140,00", "tax": "228,00", "total": "1.368,00"},
                          schema)
        assert report.field_status("total") is True


class TestIntrinsicChecks:
    def test_unparseable_money_fails_regardless_of_the_sum_rule(
        self, schema: DocumentSchema
    ) -> None:
        report = validate({"total": "see attached"}, schema)
        assert report.field_status("total") is False

    def test_unparseable_date_fails(self, schema: DocumentSchema) -> None:
        assert validate({"issued": "sometime in March"}, schema).field_status("issued") is False

    def test_enum_outside_the_declared_set_fails(self, schema: DocumentSchema) -> None:
        assert validate({"status": "pending"}, schema).field_status("status") is False

    def test_enum_inside_the_set_passes(self, schema: DocumentSchema) -> None:
        assert validate({"status": "PAID"}, schema).field_status("status") is True

    def test_pattern_is_enforced(self, schema: DocumentSchema) -> None:
        assert validate({"ref": "INV-1234"}, schema).field_status("ref") is True
        assert validate({"ref": "XX-1"}, schema).field_status("ref") is False

    def test_date_order_rule(self, schema: DocumentSchema) -> None:
        assert validate({"issued": "01/03/2026", "due": "31/03/2026"},
                        schema).field_status("issued") is True
        assert validate({"issued": "31/03/2026", "due": "01/03/2026"},
                        schema).field_status("issued") is False


class TestSignalDiscipline:
    def test_an_uncovered_field_is_unvalidated_not_validated(
        self, schema: DocumentSchema
    ) -> None:
        """`None` is a distinct answer from `True`.

        Counting untouched fields as validated would inflate the validated-but-wrong
        denominator with fields nothing ever checked.
        """
        assert validate({"note": "anything"}, schema).field_status("note") is None

    def test_uncovered_fields_are_not_penalised(self, schema: DocumentSchema) -> None:
        """Having no rule is not evidence of being wrong."""
        signal = validate({"note": "anything"}, schema).field_signal("note")
        assert 0 < signal < MAX_VALIDATION_CONTRIBUTION

    def test_the_contribution_is_capped(self, schema: DocumentSchema) -> None:
        """Rules cannot see the wrong-column failure at all, so they get a hard ceiling."""
        report = validate(
            {"subtotal": "1,140.00", "tax": "228.00", "total": "1,368.00",
             "issued": "01/03/2026", "due": "31/03/2026", "ref": "INV-1234",
             "status": "paid"},
            schema,
        )
        for field_name in ("total", "issued", "ref", "status"):
            assert report.field_signal(field_name) <= MAX_VALIDATION_CONTRIBUTION

    def test_a_failing_rule_zeroes_the_signal(self, schema: DocumentSchema) -> None:
        report = validate({"subtotal": "1.00", "tax": "1.00", "total": "500.00"}, schema)
        assert report.field_signal("total") == 0.0

    def test_the_cap_is_low_enough_to_be_meaningful(self) -> None:
        """Guards against someone quietly raising the ceiling until rules dominate."""
        assert MAX_VALIDATION_CONTRIBUTION <= 0.3


class TestWrongColumnBlindSpot:
    def test_rules_happily_pass_a_completely_fabricated_extraction(
        self, schema: DocumentSchema
    ) -> None:
        """The documented reason validation is capped, asserted rather than assumed.

        100 + 20 = 120 is arithmetically perfect and could be entirely invented. If this test
        ever fails, the rules engine has become smarter than it is and the cap can be
        revisited -- until then, this blind spot is exactly why the anchor is load-bearing.
        """
        report = validate({"subtotal": "100.00", "tax": "20.00", "total": "120.00"}, schema)
        assert report.field_status("total") is True
        assert report.n_failed == 0


class TestReportShape:
    def test_serialises(self, schema: DocumentSchema) -> None:
        payload = validate({"total": "10.00"}, schema).as_dict()
        assert "outcomes" in payload and "n_failed" in payload

    def test_error_severity_is_surfaced(self, schema: DocumentSchema) -> None:
        assert validate({"total": "not a number"}, schema).has_errors is True
