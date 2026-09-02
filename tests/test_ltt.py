"""Learn-then-Test Tier-3 -- the genuine finite-sample PAC bound (D-29).

The property that matters above every other in this repository: **an issued PAC certificate
must be valid.** These tests therefore include (a) an adversarial case where the true risk
exceeds alpha and the procedure MUST refuse, (b) a label-leakage guard proving selection never
touches the test split, and (c) a Monte-Carlo validity check: across many synthetic
calibrations whose true risk at the selected threshold is above alpha, the fraction that
wrongly certify must not exceed delta. Power is checked too, but validity comes first.
"""

from __future__ import annotations

import random

import pytest

from ledger.calibrate import (
    MIN_ACCEPTED_FIELDS,
    binomial_cdf,
    calibrate,
    tier3_ltt_threshold,
)
from ledger.metrics import FieldOutcome


def _outcomes(
    n_docs: int, per_doc: int, *, p_correct_at, rng: random.Random, prefix: str = "d"
) -> list[FieldOutcome]:  # type: ignore[no-untyped-def]
    """Synthetic fields. `p_correct_at(conf)` gives P(correct) as a function of confidence,
    so the true selective risk above any threshold is known analytically-ish."""
    out = []
    for d in range(n_docs):
        for _ in range(per_doc):
            c = round(rng.uniform(0.4, 0.999), 4)
            correct = rng.random() < p_correct_at(c)
            out.append(FieldOutcome(
                doc_id=f"{prefix}{d}", field_name="f", predicted="x", gold="x",
                correct=correct, confidence=c, gold_present=True, predicted_present=True))
    return out


def _good_model(c: float) -> float:
    """High-confidence fields are almost always right: a certifiable regime."""
    return 0.999 if c >= 0.85 else 0.90 + 0.09 * (c - 0.4) / 0.45


def _bad_model(c: float) -> float:
    """Even the most confident fields are wrong ~12% of the time: true risk > alpha=0.05
    everywhere. A valid procedure must REFUSE to certify at alpha=0.05."""
    return 0.88


class TestSelectionIsFitOnly:
    def test_selected_threshold_depends_only_on_the_fit_split(self) -> None:
        """Label-leakage guard: changing every label in the THRESH split must not move the
        selected threshold. If it did, selection would be peeking at the test data and the
        bound would be invalid."""
        rng = random.Random(1)
        fit = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="f")
        thresh_a = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        # flip every thresh label
        from dataclasses import replace
        thresh_b = [replace(o, correct=not o.correct) for o in thresh_a]
        _, diag_a = tier3_ltt_threshold(fit, thresh_a, 0.05, 0.05)
        _, diag_b = tier3_ltt_threshold(fit, thresh_b, 0.05, 0.05)
        assert diag_a.get("selected_threshold") == diag_b.get("selected_threshold")


class TestValidityAdversarial:
    def test_refuses_when_true_risk_exceeds_alpha(self) -> None:
        """The whole point. 12% error at every confidence: no honest procedure may certify
        alpha=0.05."""
        rng = random.Random(2)
        fit = _outcomes(80, 6, p_correct_at=_bad_model, rng=rng, prefix="f")
        thresh = _outcomes(80, 6, p_correct_at=_bad_model, rng=rng, prefix="t")
        lam, diag = tier3_ltt_threshold(fit, thresh, 0.05, 0.05)
        assert lam is None, diag

    def test_monte_carlo_false_certification_rate_is_at_most_delta(self) -> None:
        """Across many synthetic calibrations in a regime where the TRUE risk at any selected
        threshold is > alpha, the fraction that (wrongly) certify must be <= delta. This is the
        PAC guarantee stated as a frequency, and it is the test that would have caught the
        14.7% violation an earlier design-effect bug produced."""
        alpha, delta = 0.05, 0.05
        # true risk 8% everywhere: strictly above alpha, so every certification is a false one
        def risky(c: float) -> float:
            return 0.92
        trials, false_certs = 400, 0
        rng = random.Random(3)
        for _ in range(trials):
            fit = _outcomes(50, 5, p_correct_at=risky, rng=rng, prefix="f")
            thresh = _outcomes(50, 5, p_correct_at=risky, rng=rng, prefix="t")
            lam, _ = tier3_ltt_threshold(fit, thresh, alpha, delta)
            if lam is not None:
                false_certs += 1
        rate = false_certs / trials
        # Allow Monte-Carlo slack (binomial sd ~0.011 at 400 trials) but never a gross excess.
        assert rate <= delta + 0.03, f"false-certification rate {rate:.3f} exceeds delta"


class TestPower:
    def test_certifies_in_a_clearly_good_regime(self) -> None:
        """Where the multiplicity-crippled Holm route could not certify, LTT should -- that is
        the reason it exists. Uses a regime comparable to the real photos corpus."""
        rng = random.Random(4)
        fit = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="f")
        thresh = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        lam, diag = tier3_ltt_threshold(fit, thresh, 0.05, 0.05)
        assert lam is not None, diag
        assert diag["thresh_n_accepted"] >= MIN_ACCEPTED_FIELDS
        assert diag["p_value"] <= 0.05
        assert diag["m"] == 1

    def test_full_delta_is_spent_on_the_single_test(self) -> None:
        rng = random.Random(5)
        fit = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="f")
        thresh = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        _, diag = tier3_ltt_threshold(fit, thresh, 0.05, 0.05)
        assert diag["required_p_value"] == 0.05  # not delta/m


class TestDeffIsApplied:
    def test_clustering_makes_certification_harder(self) -> None:
        """The cluster correction must actually bite: the same data with a larger design effect
        yields a larger p-value (fewer effective samples)."""
        rng = random.Random(6)
        fit = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="f")
        thresh = _outcomes(60, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        _, d1 = tier3_ltt_threshold(fit, thresh, 0.05, 0.05, deff=1.0)
        _, d3 = tier3_ltt_threshold(fit, thresh, 0.05, 0.05, deff=3.0)
        assert d3["n_effective"] < d1["n_effective"]
        assert d3["p_value"] >= d1["p_value"]


class TestBinomialTail:
    def test_matches_brute_force(self) -> None:
        from math import comb
        for n in (5, 12, 30):
            for k in range(n + 1):
                brute = sum(comb(n, i) * 0.05**i * 0.95 ** (n - i) for i in range(k + 1))
                assert binomial_cdf(k, n, 0.05) == pytest.approx(brute, rel=1e-9)


class TestCalibrateIntegration:
    def _certify(self, fit, thresh, **kw):  # type: ignore[no-untyped-def]
        return calibrate(
            thresh, schema_id="s", schema_version="v", corpus_name="c",
            normalisation_spec_hash="h", split_manifest_hash="h2", model="m", backend="b",
            alpha=0.05, delta=0.05, prefer_tier="tier3_rigorous", fit_outcomes=fit, **kw)

    def test_a_real_tier3_certificate_issues_via_ltt(self) -> None:
        rng = random.Random(7)
        fit = _outcomes(80, 6, p_correct_at=_good_model, rng=rng, prefix="f")
        thresh = _outcomes(80, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        cert, fails = self._certify(fit, thresh)
        assert cert is not None, fails
        assert cert.tier == "tier3_rigorous"
        assert any("Learn-then-Test" in f for f in cert.flags)
        assert cert.tier3_threshold is not None

    def test_without_a_fit_split_ltt_is_not_used(self) -> None:
        """No fit split => no selection possible => the Holm route (or honest refusal), never
        a fabricated Tier-3."""
        rng = random.Random(8)
        thresh = _outcomes(80, 6, p_correct_at=_good_model, rng=rng, prefix="t")
        cert, _ = self._certify(None, thresh, allow_tier1_fallback=True)
        if cert is not None:
            assert not any("Learn-then-Test" in f for f in cert.flags)

    def test_adversarial_regime_never_gets_a_tier3_cert(self) -> None:
        rng = random.Random(9)
        fit = _outcomes(80, 6, p_correct_at=_bad_model, rng=rng, prefix="f")
        thresh = _outcomes(80, 6, p_correct_at=_bad_model, rng=rng, prefix="t")
        cert, _ = self._certify(fit, thresh)
        assert cert is None or cert.tier != "tier3_rigorous"
