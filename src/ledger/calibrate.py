"""Calibration -- turn a confidence score into a guarantee, or refuse to.

The product's headline claim is *"of the fields Ledger auto-accepts, at most alpha are wrong"*.
This module is the only thing entitled to make that claim, and it is built to refuse rather
than to degrade: if any health gate fails, the schema stays `UNCALIBRATED` and everything
routes to review. There is no "best effort" certificate, because a guarantee that quietly
weakens is worse than no guarantee at all.

Three documented ways this silently breaks, each with its countermeasure here:

1. **Document clustering.** Fields correlate within a document, so field-level exchangeability
   fails. Measured design effects of 1.84-2.45 roughly halve the effective sample; naive
   thresholds then achieve 0.105 risk against a nominal 0.10, violating in half of splits.
   -> Split by document; measure the design effect; deflate n by it (`n_eff = n / deff`).

2. **Score-refit leakage.** Fitting the score and its threshold on the same fields transfers
   the score's optimism into the threshold. A small model barely overfits, which *masks* the
   bug until capacity grows.
   -> Score is fitted on `cal_fit`, the threshold chosen on the disjoint `cal_thresh`.

3. **Tie-mass collapse.** A dying signal collapses distinct fused scores (1,702 -> 257 in the
   literature) and certified coverage with it, raising no error.
   -> A minimum distinct-score gate, checked before anything is certified.

Two tiers are reported together. Tier 1 bounds expected risk; Tier 3 certifies with
probability 1-delta. The gap between them is the honesty of the claim, so we never publish
one without the other.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ledger.metrics import FieldOutcome, coverage_at_threshold

__all__ = [
    "CalibrationCertificate",
    "GateFailure",
    "binomial_cdf",
    "calibrate",
    "design_effect",
    "tier1_threshold",
    "tier3_threshold",
]

# Health gates (ACCURACY_SPEC §4). Certification is refused, not weakened, when one fails.
MIN_DISTINCT_SCORES = 200
MIN_CAL_DOCUMENTS = 30
MIN_ACCEPTED_FIELDS = 50
DEFF_FLAG_THRESHOLD = 3.0

Tier = Literal["tier1_practical", "tier3_rigorous"]


@dataclass(frozen=True)
class GateFailure:
    gate: str
    detail: str

    def __str__(self) -> str:
        return f"{self.gate}: {self.detail}"


@dataclass
class CalibrationCertificate:
    """A first-class artifact, not a float in a config.

    Every accept/reject decision cites the certificate that produced it. A decision you
    cannot reconstruct 18 months later is a decision you cannot defend to an auditor.
    """

    schema_id: str
    schema_version: str
    corpus_name: str
    alpha: float
    delta: float
    tier: Tier
    threshold: float
    coverage: float
    achieved_risk: float
    n_calibration_documents: int
    n_calibration_fields: int
    n_accepted: int
    design_effect: float
    n_effective: float
    distinct_score_values: int
    tier1_threshold: float | None
    tier1_coverage: float | None
    tier3_threshold: float | None
    tier3_coverage: float | None
    model: str
    backend: str
    normalisation_spec_hash: str
    split_manifest_hash: str
    sampling_control: str = "none"
    # Which kinds of page evidence the calibration corpus actually contained. A threshold
    # calibrated on native-text PDFs says nothing about photographs: the score distribution
    # is different, so the guarantee does not transfer. Recorded so the engine can notice.
    evidence_mix: dict[str, int] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    flags: list[str] = field(default_factory=list)

    @property
    def certificate_id(self) -> str:
        import hashlib

        payload = json.dumps(self.as_dict(), sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, Any]:
        return {
            k: v for k, v in self.__dict__.items()
        }

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = self.as_dict() | {"certificate_id": self.certificate_id}
        p.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> CalibrationCertificate:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        data.pop("certificate_id", None)
        return cls(**data)

    def summary_line(self) -> str:
        return (
            f"certified {self.tier}: accept at score >= {self.threshold:.4f} -> "
            f"coverage {self.coverage:.3f} at risk <= {self.alpha} "
            f"(observed {self.achieved_risk:.3f}, n={self.n_accepted}, "
            f"deff={self.design_effect:.2f})"
        )


# --- clustering -------------------------------------------------------------------------


def design_effect(outcomes: Sequence[FieldOutcome]) -> float:
    """Measured design effect from within-document clustering of errors.

    Standard cluster-sampling estimator for a proportion: the ratio of the clustered variance
    of the overall error rate to the variance a simple random sample of the same size would
    have had. A value of 2.0 means the 1,000 fields you have are worth about 500.

    Measured, never assumed -- the correction is only as good as the number behind it.
    Returns 1.0 (no correction) when there is too little data to estimate it.
    """
    by_doc: dict[str, list[FieldOutcome]] = defaultdict(list)
    for o in outcomes:
        by_doc[o.doc_id].append(o)

    k = len(by_doc)
    n = len(outcomes)
    if k < 2 or n == 0:
        return 1.0

    total_errors = sum(not o.correct for o in outcomes)
    p = total_errors / n
    if p in (0.0, 1.0):
        # No variance to compare against; clustering is unmeasurable, so do not pretend.
        return 1.0

    # Ratio-estimator variance under cluster sampling.
    numerator = 0.0
    for group in by_doc.values():
        m_k = len(group)
        e_k = sum(not o.correct for o in group)
        numerator += (e_k - p * m_k) ** 2
    var_cluster = (k / (k - 1)) * numerator / (n**2)
    var_srs = p * (1 - p) / n
    if var_srs <= 0:
        return 1.0

    deff = var_cluster / var_srs
    # Clamp: below 1 means clustering *helped*, which we do not credit ourselves for.
    return max(1.0, min(deff, 20.0))


# --- tier 1: split add-one conformal ------------------------------------------------------


def tier1_threshold(outcomes: Sequence[FieldOutcome], alpha: float) -> float | None:
    """Most permissive threshold with add-one selective risk <= alpha.

    ``tau = min{t : (1 + #err>=t) / (1 + #acc>=t) <= alpha}``

    Guarantees `E[selective risk] <= alpha` under field exchangeability -- an assumption
    document clustering violates, which is exactly why Tier 3 exists.
    """
    if not outcomes:
        return None
    best: float | None = None
    for t in sorted({o.confidence for o in outcomes}, reverse=True):
        accepted = [o for o in outcomes if o.confidence >= t]
        errors = sum(not o.correct for o in accepted)
        if (1 + errors) / (1 + len(accepted)) <= alpha:
            best = t
    return best


# --- tier 3: Learn-then-Test with exact binomial tails ------------------------------------


def binomial_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p). Exact, computed in log space for stability."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p <= 0.0:
        return 1.0
    if p >= 1.0:
        return 0.0

    log_p, log_q = math.log(p), math.log1p(-p)
    total = 0.0
    for i in range(k + 1):
        log_coeff = (
            math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
        )
        total += math.exp(log_coeff + i * log_p + (n - i) * log_q)
    return min(1.0, total)


def tier3_threshold(
    outcomes: Sequence[FieldOutcome],
    alpha: float,
    delta: float,
    *,
    deff: float = 1.0,
) -> float | None:
    """PAC threshold: P(selective risk > alpha) <= delta.

    Learn-then-Test with exact binomial tail p-values and Holm step-down FWER control across
    the candidate thresholds. For each candidate we test H0: "true risk > alpha" and reject it
    only when observing this few errors would be improbable if the risk really were alpha.

    The cluster correction deflates the accepted count to `n_eff = n / deff` *before* the
    test, so correlated within-document errors cannot buy significance the data does not have.
    """
    if not outcomes or delta <= 0:
        return None

    candidates = sorted({o.confidence for o in outcomes}, reverse=True)
    if not candidates:
        return None

    tested: list[tuple[float, float, int]] = []  # (threshold, p_value, n_accepted)
    for t in candidates:
        accepted = [o for o in outcomes if o.confidence >= t]
        n_acc = len(accepted)
        if n_acc < MIN_ACCEPTED_FIELDS:
            continue
        errors = sum(not o.correct for o in accepted)

        n_eff = max(1, int(n_acc / max(deff, 1.0)))
        k_eff = round(errors / max(deff, 1.0))
        p_value = binomial_cdf(k_eff, n_eff, alpha)
        tested.append((t, p_value, n_acc))

    if not tested:
        return None

    # Holm step-down: sort ascending by p, reject while p_(i) <= delta / (m - i).
    m = len(tested)
    ordered = sorted(tested, key=lambda r: r[1])
    rejected: list[float] = []
    for i, (t, p_value, _n) in enumerate(ordered):
        if p_value <= delta / (m - i):
            rejected.append(t)
        else:
            break  # step-down stops at the first failure to reject

    if not rejected:
        return None
    # Most permissive certified threshold = the lowest one that survived.
    return min(rejected)


# --- orchestration ------------------------------------------------------------------------


def check_gates(
    outcomes: Sequence[FieldOutcome], n_documents: int, threshold: float | None
) -> list[GateFailure]:
    """Every reason we might refuse to certify. Empty list means the gates are clear."""
    failures: list[GateFailure] = []

    distinct = len({o.confidence for o in outcomes})
    if distinct < MIN_DISTINCT_SCORES:
        failures.append(GateFailure(
            "tie_mass",
            f"only {distinct} distinct score values (need >= {MIN_DISTINCT_SCORES}); a "
            f"collapsed score distribution destroys threshold calibration silently",
        ))

    if n_documents < MIN_CAL_DOCUMENTS:
        failures.append(GateFailure(
            "calibration_size",
            f"{n_documents} calibration documents (need >= {MIN_CAL_DOCUMENTS})",
        ))

    if threshold is None:
        failures.append(GateFailure(
            "no_threshold", "no threshold achieves the target risk on this calibration set"
        ))
    else:
        n_acc = coverage_at_threshold(outcomes, threshold).n_accepted
        if n_acc < MIN_ACCEPTED_FIELDS:
            failures.append(GateFailure(
                "accepted_size",
                f"only {n_acc} fields accepted at the chosen threshold "
                f"(need >= {MIN_ACCEPTED_FIELDS}) -- the bound would rest on too few samples",
            ))

    return failures


def calibrate(
    outcomes: Sequence[FieldOutcome],
    *,
    schema_id: str,
    schema_version: str,
    corpus_name: str,
    normalisation_spec_hash: str,
    split_manifest_hash: str,
    model: str,
    backend: str,
    alpha: float = 0.05,
    delta: float = 0.05,
    prefer_tier: Tier = "tier3_rigorous",
) -> tuple[CalibrationCertificate | None, list[GateFailure]]:
    """Produce a certificate, or explain why we refuse to.

    Returns `(None, failures)` when any gate fails. The caller must treat that as
    `UNCALIBRATED`: route everything to review and say so on the output. Never fall back to a
    threshold that "looks about right" -- that is precisely the marketed-confidence behaviour
    this product exists to be better than.
    """
    outcomes = list(outcomes)
    n_documents = len({o.doc_id for o in outcomes})
    deff = design_effect(outcomes)

    t1 = tier1_threshold(outcomes, alpha)
    t3 = tier3_threshold(outcomes, alpha, delta, deff=deff)

    chosen = t3 if prefer_tier == "tier3_rigorous" else t1
    chosen_tier: Tier = prefer_tier
    if chosen is None and prefer_tier == "tier3_rigorous":
        # Do NOT silently fall back to the weaker tier: a Tier 1 number presented where a
        # Tier 3 guarantee was promised is exactly the inflation move. Refuse instead.
        return None, [
            *check_gates(outcomes, n_documents, None),
            GateFailure(
                "tier3_not_reachable",
                f"no threshold certifies at alpha={alpha}, delta={delta} with deff={deff:.2f}"
                + (f" (tier 1 would have allowed {t1:.4f})" if t1 is not None else ""),
            )
        ]

    failures = check_gates(outcomes, n_documents, chosen)
    if failures or chosen is None:
        return None, failures

    cov = coverage_at_threshold(outcomes, chosen)
    flags: list[str] = []
    if deff > DEFF_FLAG_THRESHOLD:
        flags.append(
            f"design effect {deff:.2f} exceeds {DEFF_FLAG_THRESHOLD}: errors are strongly "
            f"clustered within documents; treat coverage as optimistic"
        )
    if cov.selective_risk > alpha:
        flags.append(
            f"observed risk {cov.selective_risk:.4f} exceeds alpha on the calibration set "
            f"itself -- investigate before relying on this certificate"
        )

    cert = CalibrationCertificate(
        schema_id=schema_id,
        schema_version=schema_version,
        corpus_name=corpus_name,
        alpha=alpha,
        delta=delta,
        tier=chosen_tier,
        threshold=chosen,
        coverage=cov.coverage,
        achieved_risk=cov.selective_risk,
        n_calibration_documents=n_documents,
        n_calibration_fields=len(outcomes),
        n_accepted=cov.n_accepted,
        design_effect=round(deff, 4),
        n_effective=round(len(outcomes) / deff, 2),
        distinct_score_values=len({o.confidence for o in outcomes}),
        tier1_threshold=t1,
        tier1_coverage=coverage_at_threshold(outcomes, t1).coverage if t1 is not None else None,
        tier3_threshold=t3,
        tier3_coverage=coverage_at_threshold(outcomes, t3).coverage if t3 is not None else None,
        model=model,
        backend=backend,
        normalisation_spec_hash=normalisation_spec_hash,
        split_manifest_hash=split_manifest_hash,
        flags=flags,
    )
    return cert, []
