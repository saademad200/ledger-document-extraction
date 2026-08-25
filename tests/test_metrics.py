"""Tests for the measuring instrument.

Expected values are derived BY HAND in the docstrings, never by re-running the function under
test. An instrument checked against itself proves nothing -- three ANBU campaigns were lost
optimising against instruments that were never verified.
"""

from __future__ import annotations

import pytest

from ledger.metrics import FieldOutcome as FO
from ledger.metrics import (
    coverage_at_threshold,
    distinct_score_count,
    document_stp,
    expected_calibration_error,
    false_invention_rate,
    field_exact_match,
    per_field_prf,
    summarise,
    threshold_for_risk,
    validated_but_wrong_rate,
)


def mk(
    doc: str,
    name: str,
    *,
    correct: bool,
    conf: float,
    gold_present: bool = True,
    pred_present: bool = True,
    required: bool = False,
    validated: bool | None = None,
    field_class: str = "scalar",
) -> FO:
    return FO(
        doc_id=doc,
        field_name=name,
        predicted="p" if pred_present else None,
        gold="g" if gold_present else None,
        correct=correct,
        confidence=conf,
        gold_present=gold_present,
        predicted_present=pred_present,
        required=required,
        validated=validated,
        field_class=field_class,
    )


class TestExactMatch:
    def test_hand_derived(self) -> None:
        """3 correct of 4 -> 0.75."""
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9),
            mk("d1", "b", correct=True, conf=0.8),
            mk("d2", "a", correct=True, conf=0.7),
            mk("d2", "b", correct=False, conf=0.6),
        ]
        assert field_exact_match(outcomes) == 0.75

    def test_empty_is_zero_not_error(self) -> None:
        assert field_exact_match([]) == 0.0

    def test_absent_fields_count_in_the_denominator(self) -> None:
        """Correctly returning nothing for an absent field is a correct answer.

        Excluding absent fields is how a vendor quotes a flattering number while hiding
        invention entirely.
        """
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9),
            mk("d1", "po", correct=True, conf=0.9, gold_present=False, pred_present=False),
        ]
        assert field_exact_match(outcomes) == 1.0


class TestFalseInvention:
    def test_hand_derived(self) -> None:
        """4 absent gold fields, 1 invented -> 0.25."""
        outcomes = [
            mk("d1", "po", correct=False, conf=0.9, gold_present=False, pred_present=True),
            mk("d2", "po", correct=True, conf=0.9, gold_present=False, pred_present=False),
            mk("d3", "po", correct=True, conf=0.9, gold_present=False, pred_present=False),
            mk("d4", "po", correct=True, conf=0.9, gold_present=False, pred_present=False),
            mk("d5", "total", correct=True, conf=0.9),  # present: not in the denominator
        ]
        assert false_invention_rate(outcomes) == 0.25

    def test_no_absent_fields_reports_zero_but_summary_exposes_the_denominator(self) -> None:
        """A corpus with no absent fields cannot measure invention. The count must show that."""
        outcomes = [mk("d1", "a", correct=True, conf=0.9)]
        assert false_invention_rate(outcomes) == 0.0
        assert summarise(outcomes)["n_absent_gold_fields"] == 0


class TestPerFieldPRF:
    def test_hand_derived(self) -> None:
        """field 'a': gold-present 3, predicted-present 3, correct-and-present 2.

        precision = 2/3, recall = 2/3, f1 = 2*(4/9)/(4/3) = 2/3.
        """
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9),
            mk("d2", "a", correct=True, conf=0.9),
            mk("d3", "a", correct=False, conf=0.9),
        ]
        row = per_field_prf(outcomes)["a"]
        assert row["precision"] == pytest.approx(2 / 3)
        assert row["recall"] == pytest.approx(2 / 3)
        assert row["f1"] == pytest.approx(2 / 3)
        assert row["support"] == 3.0

    def test_invention_lowers_precision_not_recall(self) -> None:
        """2 gold-present both correct, plus 1 invented on an absent field.

        recall = 2/2 = 1.0 ; precision = 2/3 (three values predicted, two right).
        """
        outcomes = [
            mk("d1", "po", correct=True, conf=0.9),
            mk("d2", "po", correct=True, conf=0.9),
            mk("d3", "po", correct=False, conf=0.9, gold_present=False, pred_present=True),
        ]
        row = per_field_prf(outcomes)["po"]
        assert row["recall"] == pytest.approx(1.0)
        assert row["precision"] == pytest.approx(2 / 3)


class TestCoverageAndRisk:
    def test_hand_derived_coverage(self) -> None:
        """Threshold 0.8 accepts confidences 0.9 and 0.8 -> 2 of 4 = 0.5 coverage.

        Of those two, one is wrong -> selective risk 0.5.
        """
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9),
            mk("d1", "b", correct=False, conf=0.8),
            mk("d2", "a", correct=True, conf=0.4),
            mk("d2", "b", correct=True, conf=0.1),
        ]
        res = coverage_at_threshold(outcomes, 0.8)
        assert res.coverage == 0.5
        assert res.selective_risk == 0.5
        assert res.n_accepted == 2
        assert res.n_errors_accepted == 1

    def test_zero_accepted_is_vacuous_not_perfect(self) -> None:
        """No accepted fields yields risk 0.0 -- which must never be read as 'no errors'."""
        outcomes = [mk("d1", "a", correct=False, conf=0.1)]
        res = coverage_at_threshold(outcomes, 0.99)
        assert res.n_accepted == 0
        assert res.selective_risk == 0.0
        assert res.coverage == 0.0

    def test_add_one_bound_has_a_minimum_sample_size(self) -> None:
        """You cannot certify 5% risk on 10 fields, however perfect they are.

        With zero errors the add-one rate is 1/(1+n), so alpha=0.05 needs n >= 19 accepted
        fields before any threshold can satisfy the bound. Ten flawless fields certify
        nothing -- which is precisely why ACCURACY_SPEC §4 gates certification on a minimum
        accepted count rather than trusting a clean-looking sample.

        The naive estimator happily returns 0.0 risk here. That gap IS the overshoot the
        plus-one exists to prevent.
        """
        outcomes = [mk("d", f"f{i}", correct=True, conf=(i + 1) / 10) for i in range(10)]
        assert threshold_for_risk(outcomes, 0.05, add_one=False) == pytest.approx(0.1)
        assert threshold_for_risk(outcomes, 0.05, add_one=True) is None

    def test_conservative_threshold_certifies_once_the_sample_is_large_enough(self) -> None:
        """30 flawless fields: 1/(1+30) = 0.032 <= 0.05, so accepting all of them is valid."""
        outcomes = [mk("d", f"f{i}", correct=True, conf=(i + 1) / 30) for i in range(30)]
        t = threshold_for_risk(outcomes, 0.05, add_one=True)
        assert t is not None
        accepted = [o for o in outcomes if o.confidence >= t]
        assert len(accepted) == 30
        assert (1 + 0) / (1 + len(accepted)) <= 0.05

    def test_conservative_accepts_strictly_less_than_naive(self) -> None:
        """Same data, both estimators: the add-one threshold is never more permissive."""
        outcomes = [
            mk("d", f"f{i}", correct=(i % 20 != 0), conf=(i + 1) / 100) for i in range(100)
        ]
        t_naive = threshold_for_risk(outcomes, 0.05, add_one=False)
        t_cons = threshold_for_risk(outcomes, 0.05, add_one=True)
        assert t_naive is not None and t_cons is not None
        assert t_cons >= t_naive

    def test_returns_none_when_no_threshold_can_satisfy_alpha(self) -> None:
        """Every field wrong: no accepted set can have risk <= 0.05, at any threshold."""
        outcomes = [mk("d", f"f{i}", correct=False, conf=(i + 1) / 10) for i in range(10)]
        assert threshold_for_risk(outcomes, 0.05) is None

    def test_summarise_reports_uncertified_when_threshold_is_in_sample(self) -> None:
        outcomes = [mk("d", f"f{i}", correct=True, conf=0.9) for i in range(5)]
        block = summarise(outcomes)
        assert block["threshold_source"] == "derived_in_sample"
        assert block["certified"] is False

    def test_summarise_marks_certified_only_with_external_threshold(self) -> None:
        outcomes = [mk("d", f"f{i}", correct=True, conf=0.9) for i in range(5)]
        block = summarise(outcomes, threshold=0.5)
        assert block["threshold_source"] == "external_calibration"
        assert block["certified"] is True


class TestDocumentSTP:
    def test_the_unit_mismatch(self) -> None:
        """The finding that would have caused a client dispute.

        3 docs x 4 required fields. Field coverage at threshold 0.5 is 11/12 = 0.917, but
        d2 has one field below threshold, so only 2 of 3 documents go straight through:
        document STP = 0.667. Quoting 0.917 as "92% of invoices post themselves" is false.
        """
        outcomes = []
        for doc in ("d1", "d2", "d3"):
            for i in range(4):
                low = doc == "d2" and i == 0
                outcomes.append(
                    mk(doc, f"f{i}", correct=True, conf=0.2 if low else 0.9, required=True)
                )

        assert coverage_at_threshold(outcomes, 0.5).coverage == pytest.approx(11 / 12)
        assert document_stp(outcomes, 0.5)["stp"] == pytest.approx(2 / 3)

    def test_accepted_but_wrong_is_a_silent_failure_not_an_stp(self) -> None:
        """All fields accepted, one wrong: the document did NOT go straight through.

        It silently posted bad data, which is worse than being queued for review.
        """
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9, required=True),
            mk("d1", "b", correct=False, conf=0.9, required=True),
        ]
        res = document_stp(outcomes, 0.5)
        assert res["stp_accepted"] == 1.0
        assert res["stp"] == 0.0
        assert res["n_silent_failures"] == 1.0

    def test_only_required_fields_gate_stp(self) -> None:
        outcomes = [
            mk("d1", "req", correct=True, conf=0.9, required=True),
            mk("d1", "opt", correct=False, conf=0.1, required=False),
        ]
        assert document_stp(outcomes, 0.5)["stp"] == 1.0


class TestValidatedButWrong:
    def test_hand_derived(self) -> None:
        """4 validated fields, 1 wrong -> 0.25. The unvalidated one is excluded."""
        outcomes = [
            mk("d1", "a", correct=True, conf=0.9, validated=True),
            mk("d1", "b", correct=True, conf=0.9, validated=True),
            mk("d2", "a", correct=True, conf=0.9, validated=True),
            mk("d2", "b", correct=False, conf=0.9, validated=True),
            mk("d3", "c", correct=False, conf=0.9, validated=None),
        ]
        res = validated_but_wrong_rate(outcomes)
        assert res["rate"] == 0.25
        assert res["n_validated"] == 4.0


class TestCalibration:
    def test_perfect_calibration_has_zero_ece(self) -> None:
        """20 fields at confidence 0.5, exactly half correct -> |0.5 - 0.5| = 0."""
        outcomes = [mk("d", f"f{i}", correct=i < 10, conf=0.5) for i in range(20)]
        assert expected_calibration_error(outcomes) == pytest.approx(0.0)

    def test_overconfidence_is_measured(self) -> None:
        """10 fields at confidence 0.9, all wrong -> ECE = |0.9 - 0.0| = 0.9."""
        outcomes = [mk("d", f"f{i}", correct=False, conf=0.9) for i in range(10)]
        assert expected_calibration_error(outcomes) == pytest.approx(0.9)


class TestHealthMetrics:
    def test_distinct_score_count_detects_collapse(self) -> None:
        """A collapsed score distribution destroys certification without raising an error."""
        healthy = [mk("d", f"f{i}", correct=True, conf=i / 100) for i in range(100)]
        collapsed = [mk("d", f"f{i}", correct=True, conf=0.9) for i in range(100)]
        assert distinct_score_count(healthy) == 100
        assert distinct_score_count(collapsed) == 1
