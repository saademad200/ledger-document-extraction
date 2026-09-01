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
    "certification_diagnostic",
    "design_effect",
    "tier1_threshold",
    "tier3_threshold",
]

# Health gates (ACCURACY_SPEC §4). Certification is refused, not weakened, when one fails.
#
# Tie-mass is a RATIO property, not an absolute count. The first version of this gate
# demanded 200 distinct scores outright, which a 30-document calibration set (210 fields at
# 7 fields per document) can never reach even when every single field has a unique score --
# it refused certification by construction rather than because anything was wrong. What
# actually destroys a threshold grid is ties *dominating* the sample.
MIN_DISTINCT_SCORES = 200          # ceiling: no benefit from demanding more than this
MIN_DISTINCT_SCORES_FLOOR = 50     # absolute floor regardless of sample size
MIN_DISTINCT_RATIO = 0.5           # distinct values as a fraction of fields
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
    # Which population this threshold was chosen against. Scalars and line-item cells have
    # error rates that differ by roughly an order of magnitude, so one pooled threshold is
    # wrong for both; each certificate names its own scope so a coverage figure can never be
    # read as covering fields it was never calibrated on.
    scope: str = "scalar_fields"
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
        # UNMEASURABLE -- and this is the dangerous branch, not a harmless one.
        #
        # A certificate is only reachable when the calibration set shows few or no errors, so
        # zero errors is *precisely* the case that governs every run this correction is meant
        # to protect. Returning 1.0 here switched the cluster correction off exactly when it
        # mattered, and an adversarial Monte Carlo measured the resulting PAC bound violated
        # on 14.7% of runs against a claimed delta of 0.05.
        #
        # With no variance to estimate from, fall back to the CONSERVATIVE bound instead of
        # the optimistic one: under perfect within-document correlation the design effect
        # equals the mean cluster size, so that is the worst case the data cannot rule out.
        return max(1.0, min(n / k, 20.0))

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

    Learn-then-Test with exact binomial tail p-values, under fixed-sequence AND Holm FWER
    control (delta/2 budget each) across the candidate thresholds. For each candidate we test
    H0: "true risk > alpha" and reject it only when observing this few errors would be
    improbable if the risk really were alpha.

    The cluster correction deflates the accepted count to `n_eff = n / deff` *before* the
    test, so correlated within-document errors cannot buy significance the data does not have.
    """
    if not outcomes or delta <= 0:
        return None

    candidates = sorted({o.confidence for o in outcomes}, reverse=True)
    if not candidates:
        return None

    tested: list[tuple[float, float, int, int]] = []  # (threshold, p, n_accepted, errors)
    for t in candidates:
        accepted = [o for o in outcomes if o.confidence >= t]
        n_acc = len(accepted)
        if n_acc < MIN_ACCEPTED_FIELDS:
            continue
        errors = sum(not o.correct for o in accepted)

        n_eff = max(1, int(n_acc / max(deff, 1.0)))
        k_eff = round(errors / max(deff, 1.0))
        p_value = binomial_cdf(k_eff, n_eff, alpha)
        tested.append((t, p_value, n_acc, errors))

    if not tested:
        return None

    # Two FWER-controlling procedures, delta/2 budget each; union of what they certify.
    #
    # NOTE (measured, D-29): on real calibration sets the fixed-sequence step below certifies
    # NOTHING, and Holm carries whatever power there is. The reason is structural, not a bug in
    # the ordering: the threshold that certifies is always INTERIOR to the candidate set --
    # it needs enough accepted fields for the binomial test to have power (ruling out the most
    # conservative candidates) yet few enough errors (ruling out the most permissive). A
    # fixed sequence that stops at the first non-rejection cannot reach an interior region from
    # either end. Holm can, but pays a /m penalty across the ~50-200 distinct thresholds, which
    # is what actually puts Tier 3 out of reach at current corpus sizes. The real fix is a
    # pre-registered single-threshold Learn-then-Test (select the threshold on the fit split,
    # test it once on the disjoint threshold split at full delta, m=1) -- specced in D-29, not
    # yet wired. The fixed-sequence block is kept because it is VALID (never certifies a false
    # positive) and cheap, and removing it would need a re-derivation; it simply does no work.
    half = delta / 2.0

    # Order by acceptance count, descending. This is a legitimate pre-specified order: it
    # depends only on the SCORE distribution, never on which fields turned out to be correct.
    # Ordering by anything label-derived would be selection, and would void the guarantee.
    fixed_sequence: list[float] = []
    for t, p_value, _n, _e in sorted(tested, key=lambda r: -r[2]):
        if p_value <= half:
            fixed_sequence.append(t)
        else:
            break

    m = len(tested)
    holm: list[float] = []
    for i, (t, p_value, _n, _e) in enumerate(sorted(tested, key=lambda r: r[1])):
        if p_value <= half / (m - i):
            holm.append(t)
        else:
            break

    rejected = fixed_sequence + holm
    if not rejected:
        return None
    # Most permissive certified threshold = the lowest that survived either procedure.
    return min(rejected)


def certification_diagnostic(
    outcomes: Sequence[FieldOutcome], alpha: float, delta: float, *, deff: float = 1.0
) -> dict[str, Any]:
    """Why certification failed, and what would fix it.

    A refusal that does not say what it would take to succeed is not actionable: the client
    hears "no" with no path forward, and the natural next move is to quietly lower alpha.

    This reports the best candidate threshold and the requirement to certify it. Two numbers
    matter and they are NOT the same, which an earlier version conflated into a self-
    contradiction (it once told a run "you need 118 accepted fields" while it had 150 and was
    still refused). The reason is multiplicity: `tier3_threshold` tests EVERY distinct
    confidence value as a candidate and controls FWER across all of them (Holm at delta/2), so
    the bar the best candidate must clear is not delta/2 but delta/2 divided by the number of
    candidates. This function now reports both bars honestly:

    * the SINGLE-THRESHOLD requirement (delta/2) -- the best case, reachable only if the grid
      were pre-registered down to one threshold (proper Learn-then-Test; see D-29); and
    * the ACTUAL multiplicity-adjusted bar the current all-distinct-values grid imposes.
    """
    best: dict[str, Any] | None = None
    m = 0
    for t in sorted({o.confidence for o in outcomes}, reverse=True):
        accepted = [o for o in outcomes if o.confidence >= t]
        if len(accepted) < MIN_ACCEPTED_FIELDS:
            continue
        m += 1
        errors = sum(not o.correct for o in accepted)
        n_eff = max(1, int(len(accepted) / max(deff, 1.0)))
        k_eff = round(errors / max(deff, 1.0))
        p_value = binomial_cdf(k_eff, n_eff, alpha)
        if best is None or p_value < best["p_value"]:
            best = {
                "threshold": t, "n_accepted": len(accepted), "errors": errors,
                "n_effective": n_eff, "errors_effective": k_eff,
                "p_value": round(p_value, 6),
            }

    # Single-threshold best case: how many error-free effective fields clear delta/2 alone.
    needed = 1
    while binomial_cdf(0, needed, alpha) > delta / 2.0 and needed < 100_000:
        needed += 1

    # The bar the best candidate actually faces under the current grid's Holm correction.
    actual_bar = (delta / 2.0) / m if m else delta / 2.0
    best_clears_single = best is not None and best["p_value"] <= delta / 2.0
    best_clears_actual = best is not None and best["p_value"] <= actual_bar

    return {
        "best_candidate": best,
        "n_candidate_thresholds": m,
        "required_p_value": delta / 2.0,
        "required_p_value_multiplicity_adjusted": round(actual_bar, 8),
        "best_clears_single_threshold_bar": best_clears_single,
        "best_clears_actual_bar": best_clears_actual,
        "min_error_free_effective_fields": needed,
        "min_error_free_actual_fields": int(needed * max(deff, 1.0)),
        "design_effect": round(deff, 4),
    }


# --- orchestration ------------------------------------------------------------------------


def required_distinct_scores(n_fields: int) -> int:
    """How many distinct confidence values a sample of this size must have.

    Scales with the sample instead of being a flat number, because a flat number is either
    unreachable on a small calibration set or trivially satisfied on a large one. Bounded
    below by an absolute floor (a handful of distinct values cannot support any threshold
    grid at all) and above by a ceiling (beyond that, finer resolution buys nothing).
    """
    return max(MIN_DISTINCT_SCORES_FLOOR, min(MIN_DISTINCT_SCORES,
                                              int(MIN_DISTINCT_RATIO * n_fields)))


def check_gates(
    outcomes: Sequence[FieldOutcome], n_documents: int, threshold: float | None
) -> list[GateFailure]:
    """Every reason we might refuse to certify. Empty list means the gates are clear."""
    failures: list[GateFailure] = []

    distinct = len({o.confidence for o in outcomes})
    required_distinct = required_distinct_scores(len(outcomes))
    if distinct < required_distinct:
        failures.append(GateFailure(
            "tie_mass",
            f"only {distinct} distinct score values across {len(outcomes)} fields "
            f"(need >= {required_distinct}); a collapsed score distribution destroys "
            f"threshold calibration silently",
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
    allow_tier1_fallback: bool = False,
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

    # Tier 1 is available as an EXPLICIT choice, never as a silent substitution. The caller
    # has to ask for it, and the certificate then carries `tier1_practical` so every
    # downstream report states the weaker guarantee rather than implying the stronger one.
    if chosen is None and prefer_tier == "tier3_rigorous" and allow_tier1_fallback \
            and t1 is not None:
        chosen, chosen_tier = t1, "tier1_practical"

    if chosen is None and prefer_tier == "tier3_rigorous":
        # Do NOT silently fall back to the weaker tier: a Tier 1 number presented where a
        # Tier 3 guarantee was promised is exactly the inflation move. Refuse instead.
        diag = certification_diagnostic(outcomes, alpha, delta, deff=deff)
        best = diag["best_candidate"]
        detail = (
            f"no threshold certifies at alpha={alpha}, delta={delta} with deff={deff:.2f}"
        )
        if best:
            detail += (
                f". Best candidate accepted {best['n_accepted']} fields with "
                f"{best['errors']} error(s) -> p={best['p_value']}. It clears the "
                f"single-threshold bar (<= {diag['required_p_value']}) but NOT the "
                f"multiplicity-adjusted bar this grid imposes "
                f"(<= {diag['required_p_value_multiplicity_adjusted']}, Holm across "
                f"{diag['n_candidate_thresholds']} candidate thresholds). Tier 3 is out of "
                f"reach here on multiplicity, not just sample size -- the fix is a "
                f"pre-registered single-threshold Learn-then-Test (see D-29) and/or more "
                f"labelled data (a single pre-registered threshold would need about "
                f"{diag['min_error_free_actual_fields']} error-free accepted fields)"
            )
        if t1 is not None:
            detail += f". Tier 1 would have allowed {t1:.4f}, but is a weaker guarantee"
        return None, [
            *check_gates(outcomes, n_documents, None),
            GateFailure("tier3_not_reachable", detail),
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
