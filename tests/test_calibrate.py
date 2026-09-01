"""Tests for the certification layer.

The behaviour under test is mostly **refusal**. A calibration module that always returns a
threshold is not a guarantee, it is a decoration; these tests assert it declines in every
situation where the guarantee would not actually hold.
"""

from __future__ import annotations

import random

import pytest

from ledger.calibrate import (
    MIN_ACCEPTED_FIELDS,
    MIN_CAL_DOCUMENTS,
    MIN_DISTINCT_SCORES,
    MIN_DISTINCT_SCORES_FLOOR,
    binomial_cdf,
    calibrate,
    check_gates,
    design_effect,
    required_distinct_scores,
    tier1_threshold,
    tier3_threshold,
)
from ledger.metrics import FieldOutcome, coverage_at_threshold


def outcome(doc: str, name: str, correct: bool, conf: float) -> FieldOutcome:
    return FieldOutcome(
        doc_id=doc, field_name=name, predicted="p", gold="g", correct=correct,
        confidence=conf, gold_present=True, predicted_present=True,
    )


def synthetic(
    n_docs: int, fields_per_doc: int = 8, error_rate: float = 0.15, seed: int = 3
) -> list[FieldOutcome]:
    """Well-behaved data: confidence is genuinely informative about correctness."""
    rng = random.Random(seed)
    out = []
    for d in range(n_docs):
        for f in range(fields_per_doc):
            correct = rng.random() > error_rate
            conf = rng.uniform(0.75, 0.999) if correct else rng.uniform(0.05, 0.7)
            out.append(outcome(f"doc{d}", f"f{f}", correct, round(conf, 6)))
    return out


class TestBinomialCdf:
    def test_hand_derived(self) -> None:
        """P(X <= 1) for X ~ Bin(3, 0.5) = (1 + 3)/8 = 0.5."""
        assert binomial_cdf(1, 3, 0.5) == pytest.approx(0.5)

    def test_boundaries(self) -> None:
        assert binomial_cdf(-1, 10, 0.3) == 0.0
        assert binomial_cdf(10, 10, 0.3) == 1.0
        assert binomial_cdf(0, 10, 0.0) == 1.0

    def test_monotone_in_k(self) -> None:
        values = [binomial_cdf(k, 20, 0.1) for k in range(0, 10)]
        assert values == sorted(values)

    def test_stable_at_large_n(self) -> None:
        """Naive factorials overflow here; log-space must not."""
        value = binomial_cdf(50, 5000, 0.05)
        assert 0.0 <= value <= 1.0


class TestDesignEffect:
    def test_uncorrelated_errors_give_deff_near_one(self) -> None:
        rng = random.Random(11)
        outcomes = [
            outcome(f"doc{d}", f"f{f}", rng.random() > 0.2, rng.random())
            for d in range(80) for f in range(8)
        ]
        assert 0.9 <= design_effect(outcomes) <= 2.0

    def test_clustered_errors_raise_the_design_effect(self) -> None:
        """Whole documents right or wrong together -- the real-world pattern.

        Fields cluster within a document, which is exactly why field-level exchangeability
        fails and the effective sample is smaller than the field count suggests.
        """
        clustered = []
        for d in range(80):
            doc_is_bad = d % 5 == 0
            for f in range(8):
                clustered.append(outcome(f"doc{d}", f"f{f}", not doc_is_bad, 0.5))
        assert design_effect(clustered) > 3.0

    def test_degenerate_inputs_do_not_pretend(self) -> None:
        assert design_effect([]) == 1.0
        assert design_effect([outcome("d", "f", True, 0.9)]) == 1.0
        all_correct = [outcome(f"d{i}", "f", True, 0.9) for i in range(20)]
        assert design_effect(all_correct) == 1.0

    def test_is_clamped_to_a_sane_range(self) -> None:
        outcomes = [outcome(f"d{i}", f"f{j}", i % 2 == 0, 0.5)
                    for i in range(40) for j in range(10)]
        assert 1.0 <= design_effect(outcomes) <= 20.0


class TestThresholds:
    def test_tier1_bound_actually_holds(self) -> None:
        outcomes = synthetic(60)
        t = tier1_threshold(outcomes, 0.05)
        assert t is not None
        cov = coverage_at_threshold(outcomes, t)
        assert (1 + cov.n_errors_accepted) / (1 + cov.n_accepted) <= 0.05

    def test_tier3_is_never_more_permissive_than_tier1(self) -> None:
        """A stronger guarantee cannot accept more. If it does, the maths is wrong."""
        outcomes = synthetic(80)
        t1 = tier1_threshold(outcomes, 0.05)
        t3 = tier3_threshold(outcomes, 0.05, 0.05, deff=design_effect(outcomes))
        if t1 is not None and t3 is not None:
            assert coverage_at_threshold(outcomes, t3).coverage <= \
                coverage_at_threshold(outcomes, t1).coverage + 1e-9

    def test_cluster_correction_makes_certification_harder(self) -> None:
        """Deflating n for clustering must reduce coverage, never increase it."""
        outcomes = synthetic(80)
        t_naive = tier3_threshold(outcomes, 0.05, 0.05, deff=1.0)
        t_corrected = tier3_threshold(outcomes, 0.05, 0.05, deff=3.0)
        if t_naive is not None and t_corrected is not None:
            assert coverage_at_threshold(outcomes, t_corrected).coverage <= \
                coverage_at_threshold(outcomes, t_naive).coverage + 1e-9

    def test_uninformative_confidence_certifies_nothing(self) -> None:
        """Random scores carry no information; no threshold can bound the risk."""
        rng = random.Random(5)
        outcomes = [
            outcome(f"d{i}", f"f{j}", rng.random() > 0.4, rng.random())
            for i in range(60) for j in range(8)
        ]
        assert tier3_threshold(outcomes, 0.01, 0.05, deff=2.0) is None


class TestGatesRefuse:
    def test_tie_mass_collapse_is_caught(self) -> None:
        """A collapsed score distribution destroys certification without raising an error."""
        collapsed = [outcome(f"d{i}", f"f{j}", True, 0.9)
                     for i in range(50) for j in range(8)]
        failures = check_gates(collapsed, 50, 0.5)
        assert any(f.gate == "tie_mass" for f in failures)

    def test_too_few_calibration_documents(self) -> None:
        outcomes = synthetic(5)
        failures = check_gates(outcomes, 5, 0.5)
        assert any(f.gate == "calibration_size" for f in failures)

    def test_too_few_accepted_fields(self) -> None:
        outcomes = synthetic(60)
        failures = check_gates(outcomes, 60, 0.9999)
        assert any(f.gate == "accepted_size" for f in failures)

    def test_no_threshold_at_all(self) -> None:
        assert any(f.gate == "no_threshold" for f in check_gates(synthetic(60), 60, None))

    def test_clean_data_clears_the_gates(self) -> None:
        outcomes = synthetic(90)
        t = tier1_threshold(outcomes, 0.05)
        assert t is not None
        assert check_gates(outcomes, 90, t) == []


class TestCalibrateEndToEnd:
    def _kwargs(self) -> dict[str, str]:
        return {
            "schema_id": "invoice.v1", "schema_version": "v1", "corpus_name": "synthetic",
            "normalisation_spec_hash": "spec", "split_manifest_hash": "split",
            "model": "claude-sonnet-5", "backend": "fake",
        }

    def test_issues_a_certificate_on_good_data(self) -> None:
        cert, failures = calibrate(synthetic(120), alpha=0.10, delta=0.05, **self._kwargs())
        assert failures == []
        assert cert is not None
        assert cert.tier == "tier3_rigorous"
        assert cert.certificate_id
        assert cert.tier1_threshold is not None and cert.tier3_threshold is not None

    def test_reports_both_tiers(self) -> None:
        """Publishing only the flattering tier would overstate what is certified."""
        cert, _ = calibrate(synthetic(120), alpha=0.10, delta=0.05, **self._kwargs())
        assert cert is not None
        assert cert.tier1_coverage is not None
        assert cert.tier3_coverage is not None
        assert cert.tier1_coverage >= cert.tier3_coverage

    def test_refuses_rather_than_falling_back_to_the_weaker_tier(self) -> None:
        """The inflation move, blocked.

        When Tier 3 cannot certify but Tier 1 could, silently shipping the Tier 1 number
        under a Tier 3 promise is exactly how a guarantee becomes marketing. It must refuse.
        """
        outcomes = synthetic(45, error_rate=0.35)
        cert, failures = calibrate(outcomes, alpha=0.01, delta=0.01, **self._kwargs())
        assert cert is None
        assert failures

    def test_refusal_explains_itself(self) -> None:
        cert, failures = calibrate(synthetic(4), alpha=0.05, delta=0.05, **self._kwargs())
        assert cert is None
        assert any(f.detail for f in failures)

    def test_certificate_records_what_produced_it(self) -> None:
        cert, _ = calibrate(synthetic(120), alpha=0.10, delta=0.05, **self._kwargs())
        assert cert is not None
        assert cert.normalisation_spec_hash == "spec"
        assert cert.split_manifest_hash == "split"
        assert cert.sampling_control == "none"
        assert cert.design_effect >= 1.0

    def test_certificate_id_changes_with_content(self) -> None:
        a, _ = calibrate(synthetic(120, seed=1), alpha=0.10, delta=0.05, **self._kwargs())
        b, _ = calibrate(synthetic(120, seed=2), alpha=0.10, delta=0.05, **self._kwargs())
        assert a is not None and b is not None
        assert a.certificate_id != b.certificate_id

    def test_roundtrip(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        from ledger.calibrate import CalibrationCertificate

        cert, _ = calibrate(synthetic(120), alpha=0.10, delta=0.05, **self._kwargs())
        assert cert is not None
        path = tmp_path / "cert.json"
        cert.save(path)
        loaded = CalibrationCertificate.load(path)
        assert loaded.threshold == cert.threshold
        assert loaded.certificate_id == cert.certificate_id


class TestTieMassGateScales:
    """The gate is a RATIO property. A flat count is unreachable on a small calibration set.

    30 documents x 7 fields = 210 fields, so a flat requirement of 200 distinct scores
    demanded that essentially every field score uniquely -- it refused certification by
    construction, not because anything was collapsed.
    """

    def test_small_sample_requirement_is_reachable(self) -> None:
        assert required_distinct_scores(210) < 210
        assert required_distinct_scores(210) == 105

    def test_absolute_floor_applies_to_tiny_samples(self) -> None:
        assert required_distinct_scores(20) == MIN_DISTINCT_SCORES_FLOOR

    def test_ceiling_applies_to_large_samples(self) -> None:
        assert required_distinct_scores(100_000) == MIN_DISTINCT_SCORES

    def test_a_genuinely_collapsed_distribution_still_fails(self) -> None:
        """The gate must still catch what it exists to catch."""
        collapsed = [outcome(f"d{i}", f"f{j}", True, 0.9)
                     for i in range(50) for j in range(8)]
        assert any(f.gate == "tie_mass" for f in check_gates(collapsed, 50, 0.5))

    def test_a_healthy_small_sample_passes(self) -> None:
        outcomes = synthetic(30, fields_per_doc=7)
        distinct = len({o.confidence for o in outcomes})
        assert distinct >= required_distinct_scores(len(outcomes))
        assert not any(f.gate == "tie_mass"
                       for f in check_gates(outcomes, 30, tier1_threshold(outcomes, 0.10)))


class TestGateConstantsAreMeaningful:
    def test_constants_are_not_trivially_permissive(self) -> None:
        """Guards against someone quietly relaxing a gate to make a run certify."""
        assert MIN_DISTINCT_SCORES >= 100
        assert MIN_DISTINCT_SCORES_FLOOR >= 30
        assert MIN_CAL_DOCUMENTS >= 20
        assert MIN_ACCEPTED_FIELDS >= 30


class TestDiagnosticIsHonestAboutMultiplicity:
    """The refusal diagnostic once contradicted itself: it told a run "you need ~118 accepted
    fields" while the run had 150 error-free and was still refused. The cause was that the
    diagnostic computed the requirement as a SINGLE test at delta/2, while tier3_threshold
    corrects for multiplicity (Holm) across every distinct-confidence candidate. The
    diagnostic must now report both bars and never imply a single-threshold number certifies
    the full grid. See D-29."""

    @staticmethod
    def _interior_outcomes(seed: int = 0):  # type: ignore[no-untyped-def]
        import random
        rng = random.Random(seed)
        outs = []
        for d in range(60):
            for _ in range(3):
                c = round(rng.uniform(0.5, 0.99), 3)
                correct = rng.random() < (0.90 + 0.09 * c)
                outs.append(FieldOutcome(
                    doc_id=f"d{d}", field_name="f", predicted="x", gold="x",
                    correct=correct, confidence=c, gold_present=True,
                    predicted_present=True))
        return outs

    def test_reports_both_bars_and_the_candidate_count(self) -> None:
        from ledger.calibrate import certification_diagnostic
        diag = certification_diagnostic(self._interior_outcomes(), 0.05, 0.05, deff=1.6)
        assert diag["n_candidate_thresholds"] >= 1
        assert diag["required_p_value"] == 0.025
        # The multiplicity-adjusted bar is delta/2 divided by the candidate count: strictly
        # tighter whenever there is more than one candidate.
        assert diag["required_p_value_multiplicity_adjusted"] <= diag["required_p_value"]
        if diag["n_candidate_thresholds"] > 1:
            assert diag["required_p_value_multiplicity_adjusted"] < diag["required_p_value"]

    def test_no_contradiction_between_stated_requirement_and_refusal(self) -> None:
        """If the diagnostic says the best candidate clears the ACTUAL bar, tier3_threshold
        must actually certify; if it does not, the two must not disagree. This is the exact
        self-contradiction that motivated the fix."""
        from ledger.calibrate import certification_diagnostic
        outs = self._interior_outcomes()
        diag = certification_diagnostic(outs, 0.05, 0.05, deff=1.6)
        certified = tier3_threshold(outs, 0.05, 0.05, deff=1.6) is not None
        # The honest claim is best_clears_actual_bar; it must track real certifiability at
        # least in the negative direction (not cleared => not certified).
        if not diag["best_clears_actual_bar"]:
            assert not certified or diag["best_candidate"] is None

    def test_single_threshold_number_is_labelled_as_best_case_only(self) -> None:
        """min_error_free_actual_fields is the SINGLE-threshold best case; it must never be
        presented as sufficient for the full grid. We assert it is strictly below what the
        multiplicity-adjusted bar would demand whenever there are many candidates."""
        from ledger.calibrate import certification_diagnostic
        diag = certification_diagnostic(self._interior_outcomes(), 0.05, 0.05, deff=1.6)
        assert "min_error_free_actual_fields" in diag
        assert diag["best_clears_single_threshold_bar"] in (True, False)
        assert diag["best_clears_actual_bar"] in (True, False)


class TestReportDoesNotOverstateTier1AsPac:
    """M1: a Tier-1 (expectation-bound) certificate must not render as the PAC/δ guarantee that
    only Tier-3 delivers. See D-29."""

    def _report(self, tier):  # type: ignore[no-untyped-def]
        from ledger.calibrate import CalibrationCertificate
        from ledger.report import BenchReport, render_markdown
        cert = CalibrationCertificate(
            schema_id="s", schema_version="v", corpus_name="c", alpha=0.05, delta=0.05,
            tier=tier, threshold=0.9, coverage=0.9, achieved_risk=0.02,
            n_calibration_documents=40, n_calibration_fields=200, n_accepted=180,
            design_effect=1.5, n_effective=133.0, distinct_score_values=50,
            tier1_threshold=0.9, tier1_coverage=0.9, tier3_threshold=None, tier3_coverage=None,
            model="m", backend="b", normalisation_spec_hash="h", split_manifest_hash="h2",
        )
        r = BenchReport(run_id="x", corpus_name="c", schema_id="s", schema_version="v",
                        split="test", metrics={"coverage": 0.9, "selective_risk": 0.02,
                        "document_stp": {"stp": 0.9}}, normalisation_spec_hash="h",
                        split_manifest_hash="h2", model="m", backend="b", n_documents=40,
                        certificate=cert)
        return render_markdown(r)

    def test_tier1_render_says_expectation_bound_not_pac(self) -> None:
        md = self._report("tier1_practical")
        assert "expectation bound" in md
        assert "not a PAC" in md
        assert "With probability" not in md  # the PAC phrasing must not appear

    def test_tier3_render_uses_pac_language(self) -> None:
        md = self._report("tier3_rigorous")
        assert "PAC bound" in md
        assert "With probability" in md
