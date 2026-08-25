"""Metrics -- the measuring instrument.

Every published number comes from here, so this module is written to be *checkable by hand*:
each metric is a small, explicit counting function with the definition in its docstring, and
the tests derive expected values manually rather than by re-implementing the same logic.

Two definitions that carry the product (`docs/ACCURACY_SPEC.md` §1):

* **Coverage @ risk** -- fraction of fields auto-accepted, subject to error among accepted
  staying at or below alpha. The headline.
* **Document straight-through** -- fraction of documents where *every required field* is
  auto-accepted. The buyer's unit. Always reported beside coverage, because field coverage
  read as document STP is how an honest measurement becomes a false claim.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "CoverageResult",
    "FieldOutcome",
    "calibration_bins",
    "coverage_at_threshold",
    "document_stp",
    "expected_calibration_error",
    "false_invention_rate",
    "field_exact_match",
    "invention_by_class",
    "per_field_prf",
    "selective_risk",
    "summarise",
    "threshold_for_risk",
    "validated_but_wrong_rate",
]


@dataclass(frozen=True)
class FieldOutcome:
    """One field on one document, after extraction and scoring.

    This is the atomic unit of every metric. `gold_present` is tracked separately from
    `predicted_present` because the interesting failure -- inventing a value for a field the
    document does not contain -- lives exactly in their disagreement.
    """

    doc_id: str
    field_name: str
    predicted: Any
    gold: Any
    correct: bool
    confidence: float
    gold_present: bool
    predicted_present: bool
    required: bool = False
    validated: bool | None = None  # None = no rule covered this field
    field_class: str = "scalar"    # "scalar" | "line_item"

    @property
    def invented(self) -> bool:
        """Returned a value where the document has none. The deadliest failure mode."""
        return self.predicted_present and not self.gold_present


@dataclass(frozen=True)
class CoverageResult:
    threshold: float
    coverage: float
    selective_risk: float
    n_accepted: int
    n_total: int
    n_errors_accepted: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "threshold": self.threshold,
            "coverage": self.coverage,
            "selective_risk": self.selective_risk,
            "n_accepted": self.n_accepted,
            "n_total": self.n_total,
            "n_errors_accepted": self.n_errors_accepted,
        }


# --- basic accuracy ---------------------------------------------------------------------


def field_exact_match(outcomes: Sequence[FieldOutcome]) -> float:
    """Fraction of fields whose normalised prediction equals the normalised gold.

    Denominator is *all* outcomes, including fields the document does not contain -- for
    those, correctly returning nothing counts as correct. Restricting to present-only fields
    would hide invention entirely, which is the number a vendor quotes when they want to
    look good.
    """
    if not outcomes:
        return 0.0
    return sum(o.correct for o in outcomes) / len(outcomes)


def false_invention_rate(outcomes: Sequence[FieldOutcome]) -> float:
    """Of the fields genuinely ABSENT from the document, how many got a value invented?

    Kill criterion K4 (release blocker) reads this number. Returns 0.0 when the corpus has no
    absent fields -- and that is itself a warning: a corpus with no absent fields cannot
    measure the failure mode at all. `summarise()` reports the denominator alongside it.
    """
    absent = [o for o in outcomes if not o.gold_present]
    if not absent:
        return 0.0
    return sum(o.invented for o in absent) / len(absent)


def invention_by_class(outcomes: Sequence[FieldOutcome]) -> dict[str, dict[str, float]]:
    """False-invention rate split by field class, with denominators.

    Added after the aggregate rate tripped a release blocker on CORD at 21.9% and the single
    number said nothing about *where*. Split by class it was unambiguous: 61 of 61 inventions
    were line-item cells and scalar over-prediction was exactly zero.

    This is REPORTING, not a redefinition. Kill criterion K4 remains the pre-registered
    aggregate; a criterion that gets narrowed the moment it trips is not a criterion.
    """
    out: dict[str, dict[str, float]] = {}
    classes = {o.field_class for o in outcomes} | {"scalar", "line_item"}
    for cls in sorted(classes):
        absent = [o for o in outcomes if not o.gold_present and o.field_class == cls]
        invented = sum(o.invented for o in absent)
        out[cls] = {
            "rate": invented / len(absent) if absent else 0.0,
            "n_absent": float(len(absent)),
            "n_invented": float(invented),
        }
    return out


def per_field_prf(outcomes: Sequence[FieldOutcome]) -> dict[str, dict[str, float]]:
    """Precision / recall / F1 per field name, over *present* gold values.

    precision = correct / predicted-present
    recall    = correct / gold-present
    """
    by_field: dict[str, list[FieldOutcome]] = defaultdict(list)
    for o in outcomes:
        by_field[o.field_name].append(o)

    result: dict[str, dict[str, float]] = {}
    for name, group in sorted(by_field.items()):
        n_pred = sum(o.predicted_present for o in group)
        n_gold = sum(o.gold_present for o in group)
        n_hit = sum(o.correct and o.gold_present for o in group)
        precision = n_hit / n_pred if n_pred else 0.0
        recall = n_hit / n_gold if n_gold else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        result[name] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": float(n_gold),
            "n_predicted": float(n_pred),
        }
    return result


# --- selective prediction ---------------------------------------------------------------


def coverage_at_threshold(outcomes: Sequence[FieldOutcome], threshold: float) -> CoverageResult:
    """Accept every field scoring >= threshold; report coverage and the risk incurred."""
    total = len(outcomes)
    accepted = [o for o in outcomes if o.confidence >= threshold]
    errors = sum(not o.correct for o in accepted)
    return CoverageResult(
        threshold=threshold,
        coverage=len(accepted) / total if total else 0.0,
        selective_risk=errors / len(accepted) if accepted else 0.0,
        n_accepted=len(accepted),
        n_total=total,
        n_errors_accepted=errors,
    )


def selective_risk(outcomes: Sequence[FieldOutcome], threshold: float) -> float:
    """P(wrong | accepted). Zero accepted fields is *vacuously* zero risk, not a good result."""
    return coverage_at_threshold(outcomes, threshold).selective_risk


def threshold_for_risk(
    outcomes: Sequence[FieldOutcome],
    alpha: float,
    *,
    add_one: bool = True,
) -> float | None:
    """Lowest threshold whose accepted set keeps risk <= alpha. `None` if none exists.

    With `add_one`, uses the conservative conformal estimator
    ``(1 + errors) / (1 + accepted)`` rather than the raw empirical rate. The plus-one is
    what makes the bound hold in expectation on unseen data instead of merely describing this
    sample -- the naive rate systematically overshoots (documented: achieved risk 0.105 at
    nominal 0.10, violating in half of splits).

    Scans candidate thresholds *descending* and returns the most permissive one that
    satisfies the bound -- the minimum over the satisfying set, which is the standard
    definition ``tau = min{t : (1 + #err>=t) / (1 + #acc>=t) <= alpha}``.

    An audit questioned whether the satisfying set must instead be *contiguous* -- i.e.
    whether the bound should be required to hold at every t' >= tau. It must not, and the
    reason is structural: with the plus-one, the highest thresholds accept only a handful of
    fields, where ``(1+0)/(1+1) = 0.5`` violates any sensible alpha. Requiring contiguity
    would therefore return None on every input, including perfect ones. The add-one
    estimator's conservatism at small n is a feature of the bound, not a violation of it.
    """
    if not outcomes:
        return None

    candidates = sorted({o.confidence for o in outcomes}, reverse=True)
    best: float | None = None
    for t in candidates:
        accepted = [o for o in outcomes if o.confidence >= t]
        errors = sum(not o.correct for o in accepted)
        rate = (
            (1 + errors) / (1 + len(accepted)) if add_one
            else (errors / len(accepted) if accepted else 0.0)
        )
        if rate <= alpha:
            best = t
    return best


def document_stp(
    outcomes: Sequence[FieldOutcome],
    threshold: float,
    *,
    required_only: bool = True,
) -> dict[str, float]:
    """Document straight-through rate: every required field accepted **and correct**.

    Correctness is part of the definition on purpose. A document whose fields were all
    auto-accepted but one of which is wrong did *not* go straight through in any sense the
    client cares about -- it silently posted bad data, which is worse than being queued.

    Returns the accepted rate, the clean rate (accepted and all correct), and the count of
    documents that were auto-accepted while carrying an error -- the silent-failure count.
    """
    by_doc: dict[str, list[FieldOutcome]] = defaultdict(list)
    for o in outcomes:
        if not required_only or o.required:
            by_doc[o.doc_id].append(o)

    if not by_doc:
        return {"stp": 0.0, "stp_accepted": 0.0, "n_documents": 0.0, "n_silent_failures": 0.0}

    n_accepted = 0
    n_clean = 0
    for fields in by_doc.values():
        all_accepted = all(f.confidence >= threshold for f in fields)
        if all_accepted:
            n_accepted += 1
            if all(f.correct for f in fields):
                n_clean += 1

    n_docs = len(by_doc)
    return {
        "stp": n_clean / n_docs,
        "stp_accepted": n_accepted / n_docs,
        "n_documents": float(n_docs),
        "n_silent_failures": float(n_accepted - n_clean),
    }


# --- calibration ------------------------------------------------------------------------


def calibration_bins(
    outcomes: Sequence[FieldOutcome], n_bins: int = 10
) -> list[dict[str, float]]:
    """Reliability-diagram bins: mean predicted confidence vs observed accuracy."""
    bins: list[list[FieldOutcome]] = [[] for _ in range(n_bins)]
    for o in outcomes:
        idx = min(int(o.confidence * n_bins), n_bins - 1)
        bins[max(idx, 0)].append(o)

    rows = []
    for i, group in enumerate(bins):
        if not group:
            rows.append({
                "bin_lower": i / n_bins, "bin_upper": (i + 1) / n_bins,
                "n": 0.0, "mean_confidence": float("nan"), "accuracy": float("nan"),
            })
            continue
        rows.append({
            "bin_lower": i / n_bins,
            "bin_upper": (i + 1) / n_bins,
            "n": float(len(group)),
            "mean_confidence": sum(o.confidence for o in group) / len(group),
            "accuracy": sum(o.correct for o in group) / len(group),
        })
    return rows


def expected_calibration_error(outcomes: Sequence[FieldOutcome], n_bins: int = 10) -> float:
    """ECE: support-weighted mean |confidence - accuracy| across bins."""
    if not outcomes:
        return 0.0
    total = len(outcomes)
    ece = 0.0
    for row in calibration_bins(outcomes, n_bins):
        if row["n"] == 0 or math.isnan(row["mean_confidence"]):
            continue
        ece += (row["n"] / total) * abs(row["mean_confidence"] - row["accuracy"])
    return ece


def validated_but_wrong_rate(outcomes: Sequence[FieldOutcome]) -> dict[str, float]:
    """Of fields that passed every validation rule covering them, how many are wrong?

    This is the honesty metric (kill criterion K6). Validation *feels* like proof --
    `subtotal + tax == total` is arithmetic, after all -- but it passes happily when all three
    values were read from the wrong column. Publishing this number is what keeps the engine
    from quietly presenting a rules engine as a correctness guarantee.
    """
    validated = [o for o in outcomes if o.validated is True]
    if not validated:
        return {"rate": 0.0, "n_validated": 0.0, "n_wrong": 0.0}
    wrong = sum(not o.correct for o in validated)
    return {
        "rate": wrong / len(validated),
        "n_validated": float(len(validated)),
        "n_wrong": float(wrong),
    }


def distinct_score_count(outcomes: Sequence[FieldOutcome]) -> int:
    """Distinct confidence values -- a health metric, not a curiosity.

    When a signal dies, the fused score collapses onto a handful of tied values and the
    threshold grid collapses with it, destroying certification *without raising an error*
    (documented: 1,702 -> 257 distinct values, certified coverage 0.030 -> 0.001).
    Asserted in CI.
    """
    return len({o.confidence for o in outcomes})


# --- summary ----------------------------------------------------------------------------


@dataclass
class Summary:
    metrics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return self.metrics


def summarise(
    outcomes: Sequence[FieldOutcome],
    *,
    alpha: float = 0.05,
    threshold: float | None = None,
) -> dict[str, Any]:
    """Full metric block for a report.

    If `threshold` is None one is derived from these same outcomes, which is fine for a
    diagnostic view but is **not** a certified number -- the threshold must come from a
    disjoint calibration split for the guarantee to mean anything. The returned dict flags
    which happened in `threshold_source`.
    """
    outcomes = list(outcomes)
    scalars = [o for o in outcomes if o.field_class == "scalar"]
    line_items = [o for o in outcomes if o.field_class == "line_item"]

    if threshold is None:
        derived = threshold_for_risk(outcomes, alpha)
        threshold_source = "derived_in_sample"
    else:
        derived = threshold
        threshold_source = "external_calibration"

    absent = [o for o in outcomes if not o.gold_present]
    block: dict[str, Any] = {
        "n_fields": len(outcomes),
        "n_documents": len({o.doc_id for o in outcomes}),
        "field_exact_match": field_exact_match(outcomes),
        "field_exact_match_scalar": field_exact_match(scalars),
        "field_exact_match_line_item": field_exact_match(line_items) if line_items else None,
        "false_invention_rate": false_invention_rate(outcomes),
        "false_invention_by_class": invention_by_class(outcomes),
        "n_absent_gold_fields": len(absent),
        "per_field": per_field_prf(outcomes),
        "expected_calibration_error": expected_calibration_error(outcomes),
        "calibration_bins": calibration_bins(outcomes),
        "validated_but_wrong": validated_but_wrong_rate(outcomes),
        "distinct_score_values": distinct_score_count(outcomes),
        "alpha": alpha,
        "threshold_source": threshold_source,
    }

    if derived is None:
        block["certified"] = False
        block["threshold"] = None
        block["coverage"] = 0.0
        block["note"] = (
            f"no threshold achieves selective risk <= {alpha}; everything routes to review"
        )
    else:
        cov = coverage_at_threshold(outcomes, derived)
        block["certified"] = threshold_source == "external_calibration"
        block["threshold"] = derived
        block["coverage"] = cov.coverage
        block["selective_risk"] = cov.selective_risk
        block["n_accepted"] = cov.n_accepted
        block["n_errors_accepted"] = cov.n_errors_accepted
        block["document_stp"] = document_stp(outcomes, derived)

    return block


def coverage_risk_curve(
    outcomes: Sequence[FieldOutcome], thresholds: Iterable[float] | None = None
) -> list[dict[str, Any]]:
    """Coverage/risk trade-off across thresholds -- the curve a client actually reads."""
    if thresholds is None:
        thresholds = sorted({o.confidence for o in outcomes})
    return [coverage_at_threshold(outcomes, t).as_dict() for t in thresholds]
