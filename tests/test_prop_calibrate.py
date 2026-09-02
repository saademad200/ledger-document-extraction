"""Property tests for `ledger.calibrate` -- the only module entitled to make a guarantee.

The certificate's claim is "of the fields Ledger auto-accepts, at most alpha are wrong". Every
number behind it is computed here, and a bug in any of them produces a certificate that looks
exactly like a valid one. So these tests check the arithmetic against first principles
(brute-force binomial tails, the add-one risk definition) and the gates against their own
stated contract, for any calibration set hypothesis can dream up.
"""

from __future__ import annotations

import math
from fractions import Fraction
from itertools import pairwise

from hypothesis import assume, given, note
from hypothesis import strategies as st

from ledger.calibrate import (
    MIN_ACCEPTED_FIELDS,
    MIN_CAL_DOCUMENTS,
    binomial_cdf,
    calibrate,
    check_gates,
    design_effect,
    tier1_threshold,
    tier3_threshold,
)
from ledger.metrics import FieldOutcome, coverage_at_threshold

probs = st.floats(min_value=0.0, max_value=1.0)
small_n = st.integers(min_value=0, max_value=40)


def _brute_cdf(k: int, n: int, p: Fraction) -> Fraction:
    return sum(
        (Fraction(math.comb(n, i)) * p**i * (1 - p) ** (n - i) for i in range(0, min(k, n) + 1)),
        Fraction(0),
    )


class TestBinomialCdf:
    @given(k=st.integers(min_value=-5, max_value=60), n=st.integers(0, 60), p=probs)
    def test_is_a_probability(self, k: int, n: int, p: float) -> None:
        assert 0.0 <= binomial_cdf(k, n, p) <= 1.0

    @given(n=st.integers(0, 60), p=probs)
    def test_monotone_non_decreasing_in_k(self, n: int, p: float) -> None:
        values = [binomial_cdf(k, n, p) for k in range(-1, n + 2)]
        assert all(a <= b for a, b in pairwise(values))
        assert values[0] == 0.0 and values[-1] == 1.0

    @given(k=st.integers(0, 30), p=probs)
    def test_monotone_non_increasing_in_n(self, k: int, p: float) -> None:
        """More trials at the same success rate can only make `<= k` failures less likely."""
        values = [binomial_cdf(k, n, p) for n in range(k, k + 40)]
        assert all(a >= b - 1e-12 for a, b in pairwise(values))

    @given(k=small_n, n=small_n,
           p=st.fractions(min_value=Fraction(0), max_value=Fraction(1), max_denominator=50))
    def test_matches_exact_rational_brute_force(self, k: int, n: int, p: Fraction) -> None:
        expected = float(_brute_cdf(k, n, p))
        got = binomial_cdf(k, n, float(p))
        note(f"expected={expected} got={got}")
        assert math.isclose(got, expected, rel_tol=1e-9, abs_tol=1e-12)

    @given(n=st.integers(1, 60), p=probs)
    def test_complement_symmetry(self, n: int, p: float) -> None:
        """P(X <= k | p) == P(X >= n-k | 1-p) == 1 - P(X <= n-k-1 | 1-p)."""
        for k in range(0, n):
            lhs = binomial_cdf(k, n, p)
            rhs = 1.0 - binomial_cdf(n - k - 1, n, 1.0 - p)
            assert math.isclose(lhs, rhs, abs_tol=1e-9)


# --- outcome generation -------------------------------------------------------------------

confidences = st.floats(min_value=0.0, max_value=1.0, allow_nan=False)


@st.composite
def outcome_sets(
    draw: st.DrawFn, *, min_size: int = 0, max_size: int = 120, max_docs: int = 40,
    error_rate: float | None = None,
) -> list[FieldOutcome]:
    n = draw(st.integers(min_value=min_size, max_value=max_size))
    n_docs = draw(st.integers(min_value=1, max_value=max_docs))
    # A small, discrete confidence grid some of the time so ties are common.
    grid = draw(st.one_of(
        st.just(None),
        st.lists(confidences, min_size=1, max_size=6),
    ))
    rate = error_rate if error_rate is not None else draw(st.floats(0.0, 1.0))
    out = []
    for i in range(n):
        conf = draw(st.sampled_from(grid)) if grid else draw(confidences)
        correct = draw(st.floats(0.0, 1.0)) >= rate
        out.append(FieldOutcome(
            doc_id=f"doc-{draw(st.integers(0, n_docs - 1))}",
            field_name=f"f{i % 7}",
            predicted="p", gold="g", correct=correct, confidence=conf,
            gold_present=True, predicted_present=True,
        ))
    return out


class TestTier1:
    @given(outcomes=outcome_sets(), alpha=st.floats(min_value=0.001, max_value=0.5))
    def test_returned_threshold_meets_the_add_one_bound(
        self, outcomes: list[FieldOutcome], alpha: float
    ) -> None:
        t = tier1_threshold(outcomes, alpha)
        if t is None:
            return
        accepted = [o for o in outcomes if o.confidence >= t]
        errors = sum(not o.correct for o in accepted)
        assert (1 + errors) / (1 + len(accepted)) <= alpha
        assert t in {o.confidence for o in outcomes}

    @given(outcomes=outcome_sets(), alpha=st.floats(min_value=0.001, max_value=0.5))
    def test_returned_threshold_is_the_most_permissive_that_qualifies(
        self, outcomes: list[FieldOutcome], alpha: float
    ) -> None:
        """Any lower distinct score would violate the bound -- otherwise coverage is being
        left on the table, which is the opposite direction of dishonest but still a bug."""
        t = tier1_threshold(outcomes, alpha)
        if t is None:
            return
        for c in {o.confidence for o in outcomes if o.confidence < t}:
            accepted = [o for o in outcomes if o.confidence >= c]
            errors = sum(not o.correct for o in accepted)
            assert (1 + errors) / (1 + len(accepted)) > alpha

    @given(outcomes=outcome_sets(), alpha=st.floats(min_value=0.001, max_value=0.5))
    def test_none_means_no_distinct_score_qualifies(
        self, outcomes: list[FieldOutcome], alpha: float
    ) -> None:
        if tier1_threshold(outcomes, alpha) is not None:
            return
        for c in {o.confidence for o in outcomes}:
            accepted = [o for o in outcomes if o.confidence >= c]
            errors = sum(not o.correct for o in accepted)
            assert (1 + errors) / (1 + len(accepted)) > alpha

    @given(outcomes=outcome_sets(min_size=1), alpha=st.floats(min_value=0.001, max_value=0.5))
    def test_all_wrong_never_certifies(self, outcomes: list[FieldOutcome], alpha: float) -> None:
        wrong = [FieldOutcome(**{**o.__dict__, "correct": False}) for o in outcomes]
        assert tier1_threshold(wrong, alpha) is None

    @given(outcomes=outcome_sets(), a=st.floats(0.001, 0.5), b=st.floats(0.001, 0.5))
    def test_a_looser_alpha_never_yields_a_stricter_threshold(
        self, outcomes: list[FieldOutcome], a: float, b: float
    ) -> None:
        lo, hi = min(a, b), max(a, b)
        t_lo, t_hi = tier1_threshold(outcomes, lo), tier1_threshold(outcomes, hi)
        if t_lo is not None:
            assert t_hi is not None and t_hi <= t_lo


class TestTier3:
    @given(outcomes=outcome_sets(), alpha=st.floats(0.001, 0.5), delta=st.floats(0.001, 0.5),
           deff=st.floats(1.0, 20.0))
    def test_a_certified_threshold_accepts_enough_fields(
        self, outcomes: list[FieldOutcome], alpha: float, delta: float, deff: float
    ) -> None:
        t = tier3_threshold(outcomes, alpha, delta, deff=deff)
        if t is None:
            return
        assert t in {o.confidence for o in outcomes}
        assert coverage_at_threshold(outcomes, t).n_accepted >= MIN_ACCEPTED_FIELDS

    @given(outcomes=outcome_sets(max_size=MIN_ACCEPTED_FIELDS - 1),
           alpha=st.floats(0.001, 0.5), delta=st.floats(0.001, 0.5))
    def test_too_few_fields_can_never_certify(
        self, outcomes: list[FieldOutcome], alpha: float, delta: float
    ) -> None:
        assert tier3_threshold(outcomes, alpha, delta) is None

    @given(outcomes=outcome_sets(min_size=1), alpha=st.floats(0.001, 0.5),
           delta=st.floats(0.001, 0.5))
    def test_all_wrong_never_certifies(
        self, outcomes: list[FieldOutcome], alpha: float, delta: float
    ) -> None:
        wrong = [FieldOutcome(**{**o.__dict__, "correct": False}) for o in outcomes]
        assert tier3_threshold(wrong, alpha, delta) is None

    @given(outcomes=outcome_sets(min_size=MIN_ACCEPTED_FIELDS, error_rate=0.0),
           alpha=st.floats(0.001, 0.5), delta=st.floats(0.001, 0.5), deff=st.floats(1.0, 20.0))
    def test_the_certified_threshold_has_a_valid_p_value_at_the_deflated_count(
        self, outcomes: list[FieldOutcome], alpha: float, delta: float, deff: float
    ) -> None:
        """Whatever FWER procedure admitted it, the accepted set at `t` must itself pass the
        single-test bar at delta/2 -- Holm and fixed-sequence are both at least that strict."""
        t = tier3_threshold(outcomes, alpha, delta, deff=deff)
        if t is None:
            return
        cov = coverage_at_threshold(outcomes, t)
        # The correction is measured on the accepted subset itself; the caller's split-wide
        # `deff` is diagnostic only (see tier3_ltt_threshold).
        deff_acc = max(design_effect([o for o in outcomes if o.confidence >= t]), 1.0)
        n_eff = max(1, int(cov.n_accepted / deff_acc))
        k_eff = math.ceil(cov.n_errors_accepted / deff_acc)  # ceil: errors never round away
        assert binomial_cdf(k_eff, n_eff, alpha) <= delta / 2.0 + 1e-12


class TestDesignEffect:
    @given(outcomes=outcome_sets())
    def test_always_within_documented_clamp(self, outcomes: list[FieldOutcome]) -> None:
        assert 1.0 <= design_effect(outcomes) <= 20.0

    @given(outcomes=outcome_sets(min_size=2, max_docs=1))
    def test_a_single_document_is_unmeasurable_and_uncorrected(
        self, outcomes: list[FieldOutcome]
    ) -> None:
        assert design_effect(outcomes) == 1.0

    @given(outcomes=outcome_sets(min_size=4, error_rate=0.0),
           flip=st.sampled_from([True, False]))
    def test_no_variance_falls_back_to_mean_cluster_size(
        self, outcomes: list[FieldOutcome], flip: bool
    ) -> None:
        """Zero (or total) error is the case every certificate is reached through; the
        correction must be the conservative bound there, never silently 1.0."""
        assume(len({o.doc_id for o in outcomes}) >= 2)
        uniform = [FieldOutcome(**{**o.__dict__, "correct": flip}) for o in outcomes]
        k = len({o.doc_id for o in uniform})
        expected = max(1.0, min(len(uniform) / k, 20.0))
        assert design_effect(uniform) == expected


class TestGates:
    @given(outcomes=outcome_sets(), n_docs=st.integers(0, 100),
           threshold=st.one_of(st.none(), confidences))
    def test_too_few_accepted_fields_is_always_a_named_failure(
        self, outcomes: list[FieldOutcome], n_docs: int, threshold: float | None
    ) -> None:
        failures = check_gates(outcomes, n_docs, threshold)
        gates = {f.gate for f in failures}
        if threshold is None:
            assert "no_threshold" in gates
        elif coverage_at_threshold(outcomes, threshold).n_accepted < MIN_ACCEPTED_FIELDS:
            assert "accepted_size" in gates
        if n_docs < MIN_CAL_DOCUMENTS:
            assert "calibration_size" in gates

    @given(outcomes=outcome_sets(max_size=200, max_docs=60),
           alpha=st.floats(0.01, 0.3), delta=st.floats(0.01, 0.3),
           prefer=st.sampled_from(["tier3_rigorous", "tier1_practical"]),
           fallback=st.booleans())
    def test_a_certificate_is_never_issued_below_the_gates(
        self, outcomes: list[FieldOutcome], alpha: float, delta: float, prefer: str,
        fallback: bool
    ) -> None:
        """Whatever the inputs, a certificate that exists rests on at least
        MIN_ACCEPTED_FIELDS accepted fields and MIN_CAL_DOCUMENTS documents, and its stated
        threshold really does accept that many."""
        cert, failures = calibrate(
            outcomes, schema_id="s", schema_version="v", corpus_name="c",
            normalisation_spec_hash="h", split_manifest_hash="m", model="m", backend="b",
            alpha=alpha, delta=delta, prefer_tier=prefer,  # type: ignore[arg-type]
            allow_tier1_fallback=fallback,
        )
        if cert is None:
            assert failures, "a refusal must say why"
            return
        assert not failures
        assert cert.n_accepted >= MIN_ACCEPTED_FIELDS
        assert cert.n_calibration_documents >= MIN_CAL_DOCUMENTS
        assert cert.n_accepted == coverage_at_threshold(outcomes, cert.threshold).n_accepted
        assert 1.0 <= cert.design_effect <= 20.0
        assert 0.0 <= cert.coverage <= 1.0 and 0.0 <= cert.achieved_risk <= 1.0
        if prefer == "tier3_rigorous" and not fallback:
            assert cert.tier == "tier3_rigorous"
        if cert.tier == "tier1_practical":
            # The weaker tier is only ever reached by an explicit request.
            assert prefer == "tier1_practical" or fallback
