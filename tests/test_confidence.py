"""Tests for signal fusion.

These pin **orderings and invariants**, not specific score values. The prior weights are
hand-set and will be replaced by `fit()` on real calibration data; asserting their exact
outputs would be asserting the author's own priors back at himself, which is how a search
comes to prove its own premise. The orderings below are what must survive refitting.
"""

from __future__ import annotations

import math
import random

import pytest

from ledger.anchor import Anchor, match_quality
from ledger.confidence import (
    FEATURE_NAMES,
    AgreementPattern,
    ConfidenceModel,
    Signals,
    agreement_pattern,
)


def sig(**kw: float) -> Signals:
    return Signals(**kw)  # type: ignore[arg-type]


class TestAgreementIsAsymmetric:
    def test_agreement_is_only_weak_positive_evidence(self) -> None:
        """Two readings agreeing must not read as near-certainty.

        They share failure modes, so they agree on hallucinations too. A high `both_agree`
        score is what lets agreement override an absent anchor -- the one case agreement
        provably cannot detect.
        """
        assert AgreementPattern.SCORES[AgreementPattern.BOTH_AGREE] < 0.85

    def test_disagreement_is_strong_negative_evidence(self) -> None:
        """Two structurally different readings differed: at least one is definitely wrong."""
        assert AgreementPattern.SCORES[AgreementPattern.DISAGREE] < 0.15

    def test_hunter_only_is_the_worst_pattern(self) -> None:
        """The invention-on-absence fingerprint must be the lowest-scoring pattern."""
        assert AgreementPattern.SCORES[AgreementPattern.HUNTER_ONLY] == min(
            AgreementPattern.SCORES.values()
        )

    def test_no_mapper_is_neutral(self) -> None:
        """No cross-check ran; that is not evidence in either direction."""
        assert AgreementPattern.SCORES[AgreementPattern.NO_MAPPER] == pytest.approx(0.5, abs=0.1)


class TestAgreementClassification:
    def test_patterns(self) -> None:
        assert agreement_pattern("a", "a") == AgreementPattern.BOTH_AGREE
        assert agreement_pattern("a", "b") == AgreementPattern.DISAGREE
        assert agreement_pattern("a", None) == AgreementPattern.HUNTER_ONLY
        assert agreement_pattern(None, "b") == AgreementPattern.MAPPER_ONLY
        assert agreement_pattern(None, None) == AgreementPattern.BOTH_NULL
        assert agreement_pattern("a", None, mapper_ran=False) == AgreementPattern.NO_MAPPER

    def test_empty_string_counts_as_absent(self) -> None:
        assert agreement_pattern("", "") == AgreementPattern.BOTH_NULL

    def test_caller_supplied_equality_wins(self) -> None:
        """Schema-aware equality: `1,368.00` and `1368.00` are the same reading."""
        assert agreement_pattern("1,368.00", "1368.00", equal=True) == \
            AgreementPattern.BOTH_AGREE


class TestAnchorDominates:
    def test_agreement_cannot_rescue_an_absent_anchor(self) -> None:
        """THE invariant. Both readings agreeing on a value that is not on the page must
        score below a single reading of a value that IS on the page."""
        model = ConfidenceModel()
        agreed_hallucination = sig(
            anchor_quality=0.0, anchor_uniqueness=0.0,
            agreement=AgreementPattern.SCORES[AgreementPattern.BOTH_AGREE],
            validation=0.25, spatial_coherence=1.0, page_quality=0.95, field_prior=0.5,
        )
        lone_anchored = sig(
            anchor_quality=1.0, anchor_uniqueness=1.0,
            agreement=AgreementPattern.SCORES[AgreementPattern.NO_MAPPER],
            validation=0.125, spatial_coherence=1.0, page_quality=0.95, field_prior=0.5,
        )
        assert model.score(agreed_hallucination) < model.score(lone_anchored)

    def test_perfect_validation_cannot_rescue_an_absent_anchor(self) -> None:
        """Arithmetic that checks out on values read from the wrong column."""
        model = ConfidenceModel()
        clean_rules_no_anchor = sig(
            anchor_quality=0.0, anchor_uniqueness=0.0, agreement=0.5, validation=0.25,
            spatial_coherence=1.0, page_quality=0.95, field_prior=1.0,
        )
        assert model.score(clean_rules_no_anchor) < 0.5

    def test_validation_alone_cannot_cross_the_threshold(self) -> None:
        """The explicit guard: rules passing with no anchor and no agreement stays below."""
        model = ConfidenceModel()
        signals = sig(
            anchor_quality=0.1, anchor_uniqueness=0.0, agreement=0.1, validation=0.25,
            spatial_coherence=1.0, page_quality=1.0, field_prior=1.0,
        )
        assert model.score_capped(signals, accept_threshold=0.4) < 0.4


class TestMatchQualityOrdering:
    def test_kinds_are_ordered(self) -> None:
        exact = match_quality(Anchor("exact", similarity=1.0, occurrences=1))
        normalised = match_quality(Anchor("normalised", similarity=1.0, occurrences=1))
        fuzzy = match_quality(Anchor("fuzzy", similarity=0.9, occurrences=1))
        no_text = match_quality(Anchor("no_text"))
        absent = match_quality(Anchor("absent"))
        assert exact > normalised > fuzzy > no_text > absent

    def test_fuzzy_never_exceeds_its_own_base_strength(self) -> None:
        """A near-perfect fuzzy match must still rank below a normalised one.

        Blending in similarity used to push fuzzy above its base, because similarity is
        >= the fuzzy threshold by construction.
        """
        best_fuzzy = match_quality(Anchor("fuzzy", similarity=1.0, occurrences=1))
        worst_normalised = match_quality(Anchor("normalised", similarity=1.0, occurrences=9))
        assert best_fuzzy <= 0.56
        assert best_fuzzy < match_quality(Anchor("normalised", similarity=1.0, occurrences=1))
        assert worst_normalised > 0.0

    def test_fuzzy_at_the_threshold_is_barely_evidence(self) -> None:
        at_threshold = match_quality(Anchor("fuzzy", similarity=0.85, occurrences=1))
        near_perfect = match_quality(Anchor("fuzzy", similarity=0.99, occurrences=1))
        assert at_threshold < near_perfect
        assert at_threshold < 0.4


class TestFitting:
    def test_fitting_improves_separation(self) -> None:
        """A fitted model must separate the classes it was shown."""
        random.seed(7)
        samples, labels = [], []
        for _ in range(400):
            correct = random.random() < 0.5
            samples.append(sig(
                anchor_quality=random.uniform(0.6, 1.0) if correct else random.uniform(0.0, 0.4),
                anchor_uniqueness=random.random(),
                agreement=0.75 if correct else 0.08,
                validation=random.choice([0.0, 0.125, 0.25]),
                spatial_coherence=random.random(),
                page_quality=random.choice([0.45, 0.75, 0.95]),
                field_prior=random.random(),
            ))
            labels.append(correct)

        model = ConfidenceModel().fit(samples, labels)
        assert model.fitted and model.n_train == 400

        pos = [model.score(s) for s, y in zip(samples, labels, strict=True) if y]
        neg = [model.score(s) for s, y in zip(samples, labels, strict=True) if not y]
        assert sum(pos) / len(pos) > sum(neg) / len(neg) + 0.3

    def test_one_class_calibration_data_is_refused(self) -> None:
        """All-correct calibration data cannot separate anything.

        Fitting it anyway yields a confident-looking constant score -- exactly the kind of
        degenerate instrument that makes every downstream number meaningless.
        """
        samples = [sig() for _ in range(50)]
        with pytest.raises(ValueError, match="only one class"):
            ConfidenceModel().fit(samples, [True] * 50)

    def test_mismatched_inputs_are_refused(self) -> None:
        with pytest.raises(ValueError):
            ConfidenceModel().fit([sig()], [True, False])


class TestNumericSafety:
    def test_scores_stay_in_the_open_unit_interval(self) -> None:
        model = ConfidenceModel(weights=[500.0] * len(FEATURE_NAMES), bias=-1000.0)
        assert 0.0 <= model.score(sig(anchor_quality=1.0)) <= 1.0
        assert 0.0 <= model.score(sig()) <= 1.0

    def test_extreme_weights_do_not_overflow(self) -> None:
        """A sigmoid written naively overflows on large negative input."""
        model = ConfidenceModel(weights=[0.0] * len(FEATURE_NAMES), bias=-800.0)
        value = model.score(sig())
        assert math.isfinite(value) and value >= 0.0


class TestSerialisation:
    def test_roundtrip(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        model = ConfidenceModel(weights=[1.0] * len(FEATURE_NAMES), bias=0.5, fitted=True)
        path = tmp_path / "model.json"
        model.save(path)
        loaded = ConfidenceModel.load(path)
        assert loaded.weights == model.weights and loaded.bias == model.bias

    def test_feature_layout_mismatch_is_refused(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        """Weights fitted against different features would silently scramble every score."""
        import json

        path = tmp_path / "model.json"
        path.write_text(json.dumps({
            "weights": [1.0, 2.0], "bias": 0.0, "fitted": True, "n_train": 10,
            "feature_names": ["something", "else"],
        }))
        with pytest.raises(ValueError, match="Refit before use"):
            ConfidenceModel.load(path)


class TestSignalHelpers:
    def test_uniqueness_decays_continuously(self) -> None:
        values = [Signals.uniqueness_from_occurrences(n) for n in (1, 2, 3, 10)]
        assert values == sorted(values, reverse=True)
        assert values[0] == 1.0
        assert len(set(values)) == len(values)  # continuous, not collapsed onto ties

    def test_page_quality_ordering(self) -> None:
        native = Signals.page_quality_from(has_text_layer=True, is_native_pdf=True)
        text_only = Signals.page_quality_from(has_text_layer=True, is_native_pdf=False)
        scan_hi = Signals.page_quality_from(has_text_layer=False, is_native_pdf=False, dpi=300)
        scan_lo = Signals.page_quality_from(has_text_layer=False, is_native_pdf=False, dpi=72)
        assert native > text_only > scan_hi > scan_lo

    def test_vector_matches_declared_feature_order(self) -> None:
        """A silent reordering here would scramble every fitted weight."""
        s = sig(anchor_quality=0.11, anchor_uniqueness=0.22, agreement=0.33,
                validation=0.44, spatial_coherence=0.55, page_quality=0.66,
                field_prior=0.77)
        assert s.as_vector() == [0.11, 0.22, 0.33, 0.44, 0.55, 0.66, 0.77]
        assert len(FEATURE_NAMES) == len(s.as_vector())
