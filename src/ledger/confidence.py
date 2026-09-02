"""Confidence -- fuse orthogonal signals into one continuous score per field.

Three properties are non-negotiable here, each because breaking it breaks the guarantee in a
way that raises no error:

1. **Low capacity.** The fusion model is a small logistic regression, not a gradient-boosted
   tree. A high-capacity score fitted on the calibration set transfers its own optimism into
   the threshold -- measured in the literature at coverage 0.416 against a nominal 0.10 risk
   budget, violating in 95% of splits. A five-parameter model barely overfits, which is
   exactly why it is the right choice.

2. **Continuity.** Every feature contributes a continuous component. Discrete features
   collapse the fused score onto a few tied values, and a collapsed score collapses the
   threshold grid with it -- certified coverage falling 0.030 to 0.001 *without an exception
   being raised*. `distinct_score_values` is monitored for this.

3. **Orthogonality.** Five of the seven signals need no model call at all. An ensemble of one
   model's opinions cannot detect that model's systematic errors; page geometry and page text
   can.

Validation is capped (`MAX_VALIDATION_CONTRIBUTION`) and asserted never to carry a field over
the accept threshold on its own -- rules pass happily on values read from the wrong column.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from ledger.validate import MAX_VALIDATION_CONTRIBUTION

__all__ = [
    "FEATURE_NAMES",
    "AgreementPattern",
    "ConfidenceModel",
    "Signals",
    "agreement_pattern",
]


# --- agreement --------------------------------------------------------------------------


class AgreementPattern:
    """Named Hunter/Mapper outcomes, ordered by how much they should worry us."""

    BOTH_AGREE = "both_agree"
    HUNTER_ONLY = "hunter_only"      # invention-on-absence fingerprint
    MAPPER_ONLY = "mapper_only"      # Hunter's query missed a non-salient field
    BOTH_NULL = "both_null"
    DISAGREE = "disagree"
    NO_MAPPER = "no_mapper"          # single-pass fast path: no cross-check was run

    # Deliberately ASYMMETRIC, because the evidence is asymmetric.
    #
    # Agreement is weak evidence *for* correctness: two readings of the same document by the
    # same model family share failure modes, so they agree on hallucinations too. Cross-model
    # agreement AUROC underperforms single-model confidence on several datasets.
    #
    # Disagreement, however, is strong evidence *against*: two structurally different readings
    # produced different answers, so at least one of them is wrong.
    #
    # A symmetric scale (0.9 agree / 0.25 disagree) lets agreement partially override an
    # absent anchor, which is precisely the case agreement cannot detect. So `both_agree`
    # sits only modestly above neutral, while the negative patterns sit far below it.
    SCORES: ClassVar[dict[str, float]] = {
        BOTH_AGREE: 0.75,   # weak positive
        BOTH_NULL: 0.70,    # agreeing that nothing is there is likewise only weak evidence
        NO_MAPPER: 0.50,    # neutral: no cross-check ran, so it says nothing either way
        MAPPER_ONLY: 0.30,
        DISAGREE: 0.08,     # strong negative
        HUNTER_ONLY: 0.05,  # strongest negative: the invention-on-absence fingerprint
    }


def agreement_pattern(
    hunter_value: object,
    mapper_value: object,
    *,
    mapper_ran: bool = True,
    equal: bool | None = None,
) -> str:
    """Classify one field's Hunter/Mapper outcome.

    `equal` lets the caller supply schema-aware normalised equality; without it we fall back
    to a plain comparison, which is only correct for already-normalised inputs.
    """
    if not mapper_ran:
        return AgreementPattern.NO_MAPPER

    h_present = hunter_value is not None and str(hunter_value).strip() != ""
    m_present = mapper_value is not None and str(mapper_value).strip() != ""

    if not h_present and not m_present:
        return AgreementPattern.BOTH_NULL
    if h_present and not m_present:
        return AgreementPattern.HUNTER_ONLY
    if m_present and not h_present:
        return AgreementPattern.MAPPER_ONLY

    same = equal if equal is not None else (hunter_value == mapper_value)
    return AgreementPattern.BOTH_AGREE if same else AgreementPattern.DISAGREE


# --- feature vector ---------------------------------------------------------------------

FEATURE_NAMES: tuple[str, ...] = (
    "anchor_quality",
    "anchor_uniqueness",
    "agreement",
    "validation",
    "spatial_coherence",
    "page_quality",
    "field_prior",
)


@dataclass
class Signals:
    """The seven signals for one field on one document. All in [0, 1], all continuous."""

    anchor_quality: float = 0.5
    anchor_uniqueness: float = 1.0
    agreement: float = 0.55
    validation: float = MAX_VALIDATION_CONTRIBUTION / 2
    spatial_coherence: float = 1.0
    page_quality: float = 0.7
    field_prior: float = 0.5

    def as_vector(self) -> list[float]:
        return [getattr(self, name) for name in FEATURE_NAMES]

    def as_dict(self) -> dict[str, float]:
        return asdict(self)

    @staticmethod
    def uniqueness_from_occurrences(occurrences: int) -> float:
        """Continuous decay: 1 occurrence is decisive, many occurrences barely narrow it."""
        if occurrences <= 0:
            return 0.0
        return 1.0 / (1.0 + 0.25 * (occurrences - 1))

    @staticmethod
    def page_quality_from(
        *,
        has_text_layer: bool,
        is_native_pdf: bool,
        dpi: int | None = None,
        ocr_confidence: float | None = None,
    ) -> float:
        """How much the page itself supports a reliable read.

        A native text layer is the strongest ground we can stand on; a low-dpi photograph
        read by OCR is the weakest. Continuous in dpi and in the recogniser's own confidence,
        so scanned pages do not all tie -- ties in this feature propagate straight into the
        fused score and collapse the threshold grid.
        """
        base = 0.95 if (has_text_layer and is_native_pdf) else 0.75 if has_text_layer else 0.45
        if dpi is not None:
            base *= min(1.0, 0.55 + 0.45 * min(dpi, 300) / 300)
        if ocr_confidence is not None:
            # OCR text is real evidence, but it is second-hand: cap its contribution and let
            # a hesitant recogniser pull it down.
            base *= 0.6 + 0.4 * max(0.0, min(1.0, ocr_confidence))
        return round(max(0.0, min(1.0, base)), 6)


# --- model ------------------------------------------------------------------------------


@dataclass
class ConfidenceModel:
    """Logistic regression over the seven signals. Small on purpose.

    Ships with hand-set prior weights so the engine produces a sensible continuous score
    *before* any calibration data exists. That state is honest, not certified: `fitted` is
    False, and the calibration layer refuses to issue a certificate from an unfitted model.
    """

    # Prior weights, in FEATURE_NAMES order. The anchor dominates by design: it is the only
    # signal that can contradict the model using evidence the model did not produce. These
    # are replaced by `fit()` during calibration; they exist so an uncalibrated schema still
    # produces a sensibly *ordered* score (which is all an uncalibrated schema may claim).
    weights: list[float] = field(
        default_factory=lambda: [4.2, 1.0, 1.6, 0.9, 0.6, 0.8, 0.4]
    )
    bias: float = -3.4
    fitted: bool = False
    n_train: int = 0
    feature_names: tuple[str, ...] = FEATURE_NAMES

    # --- inference ----------------------------------------------------------------------

    def score(self, signals: Signals) -> float:
        """Probability the field is correct, in (0, 1)."""
        z = self.bias + sum(w * x for w, x in zip(self.weights, signals.as_vector(),
                                                  strict=True))
        return _sigmoid(z)

    def score_capped(self, signals: Signals, *, accept_threshold: float | None = None) -> float:
        """Deprecated alias for `score`. The threshold-dependent cap has been removed.

        It made the score a function of the very threshold being calibrated: the calibration
        splits ran without a certificate (so uncapped) while deployment ran with one (so
        capped), which meant the hypothesis family was indexed over different scores than the
        deployed accept set. The published coverage described an accept set that never existed.

        The guards it was trying to express are now **decision-stage overrides** in
        `ledger.engine`, which can only ever shrink the accepted set relative to the
        calibrated threshold -- so risk can only move down, never up.
        """
        del accept_threshold  # retained for call-site compatibility; deliberately unused
        return self.score(signals)

    # --- fitting ------------------------------------------------------------------------

    def fit(
        self,
        samples: list[Signals],
        labels: list[bool],
        *,
        epochs: int = 400,
        lr: float = 0.15,
        l2: float = 0.05,
    ) -> ConfidenceModel:
        """Fit by gradient descent with L2. Pure Python: no numpy, fully auditable.

        L2 is deliberately non-trivial. This model is fitted on the calibration *fit* half and
        its threshold is chosen on the disjoint *threshold* half; regularisation keeps the
        already-small capacity from creeping up as features are added later.
        """
        if not samples or len(samples) != len(labels):
            raise ValueError("fit needs matching non-empty samples and labels")
        if len(set(labels)) < 2:
            # One-class calibration data cannot separate anything. Refusing here prevents a
            # degenerate model producing a confident-looking constant score.
            raise ValueError(
                "calibration data has only one class; a confidence model cannot be fitted "
                "(all fields correct, or all wrong)"
            )

        n_features = len(FEATURE_NAMES)
        w = [0.0] * n_features
        b = 0.0
        xs = [s.as_vector() for s in samples]
        ys = [1.0 if y else 0.0 for y in labels]
        n = len(xs)

        for _ in range(epochs):
            gw = [0.0] * n_features
            gb = 0.0
            for x, y in zip(xs, ys, strict=True):
                p = _sigmoid(b + sum(wi * xi for wi, xi in zip(w, x, strict=True)))
                err = p - y
                for j in range(n_features):
                    gw[j] += err * x[j]
                gb += err
            for j in range(n_features):
                w[j] -= lr * (gw[j] / n + l2 * w[j])
            b -= lr * (gb / n)

        self.weights = w
        self.bias = b
        self.fitted = True
        self.n_train = n
        return self

    # --- io -----------------------------------------------------------------------------

    def weights_hash(self) -> str:
        """Identity of the scoring function, pinned on every certificate calibrated against it.

        A threshold is a statement about ONE score distribution: the one this model's weights
        produce. Apply it to scores from different weights and the coverage and risk figures
        on the certificate describe nothing. The engine therefore refuses a certificate whose
        `confidence_model_hash` does not equal the hash of the model it is actually scoring
        with -- the failure that produced PSI 3.5 on the very corpus a certificate was
        calibrated on, because the fitted model had never been published beside it.
        """
        import hashlib

        payload = json.dumps(
            {"weights": self.weights, "bias": self.bias, "fitted": self.fitted,
             "feature_names": list(self.feature_names)},
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        return {
            "weights": self.weights,
            "bias": self.bias,
            "fitted": self.fitted,
            "n_train": self.n_train,
            "feature_names": list(self.feature_names),
        }

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> ConfidenceModel:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        model = cls(
            weights=data["weights"],
            bias=data["bias"],
            fitted=data.get("fitted", False),
            n_train=data.get("n_train", 0),
        )
        stored = tuple(data.get("feature_names", FEATURE_NAMES))
        if stored != FEATURE_NAMES:
            # Loading weights fitted against a different feature layout would silently
            # scramble the score -- every field would get a plausible, meaningless number.
            raise ValueError(
                f"confidence model was fitted on features {stored}, but this build uses "
                f"{FEATURE_NAMES}. Refit before use."
            )
        return model


def _sigmoid(z: float) -> float:
    # Branch on sign to avoid overflow in exp for large-magnitude inputs.
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    e = math.exp(z)
    return e / (1.0 + e)
