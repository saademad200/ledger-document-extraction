"""Score-distribution drift -- the monitor that decides whether a certificate still applies.

A calibration certificate is a statement about ONE population: the documents whose fused
scores were used to choose the threshold. It says nothing about documents that look
different, and the failure it invites is silent -- the threshold keeps being applied, the
scores underneath it have moved, and the published risk bound quietly stops describing what
is being auto-accepted. The Model-QA audit named this the single biggest threat to the bound
holding on a client's future documents (docs/elevation/statistical-integrity.md, M3).

Until now the only protection was categorical: the engine refuses a document whose page
*evidence type* (native text vs OCR) was absent from calibration. That catches a scanner
appearing in a native-PDF pipeline; it does not catch a new vendor, a new language, or a
slow decline in scan quality, all of which shift the score distribution while every page still
says "ocr".

This module measures the shift directly. The reference is the score distribution of the
calibration threshold split -- exactly the population the certificate was earned on -- and it
is published beside the certificate (`<schema_id>.scores.json`) at the same time, so it can
never be out of step with the threshold it guards. A live batch is compared to it with two
standard, distribution-free statistics:

* **PSI** (population stability index) on a fixed 20-bin grid over [0, 1]. The conventional
  reading is pre-registered here rather than chosen after seeing a batch: < 0.10 stable,
  0.10-0.20 moderate shift (warn), >= 0.20 significant shift (the certificate should not be
  applied to this batch without re-calibration).
* **KS** (two-sample Kolmogorov-Smirnov D) as a second, bin-free view, reported alongside.

What this is NOT: a per-document decision. Drift is a property of a batch, so the verdict is
issued for a batch and the honest action on "shifted" is to route the batch to review and
re-calibrate -- not to nudge the threshold. It is also not a guarantee of its own: PSI is a
heuristic with a conventional threshold, stated as such.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

__all__ = [
    "N_BINS",
    "PSI_SHIFTED",
    "PSI_WARN",
    "DriftVerdict",
    "ReferenceScores",
    "assess_drift",
    "ks_statistic",
    "psi",
    "score_histogram",
]

N_BINS = 20
# Pre-registered PSI thresholds (conventional). Fixed here so a batch can never be judged
# against a line drawn after looking at it.
PSI_WARN = 0.10
PSI_SHIFTED = 0.20
# Below this many scores a drift verdict is not meaningful; report it as inconclusive.
MIN_SCORES = 30

Verdict = Literal["stable", "moderate_shift", "shifted", "inconclusive"]


def score_histogram(scores: Iterable[float], n_bins: int = N_BINS) -> list[float]:
    """Proportion of scores in each of `n_bins` equal-width bins over [0, 1]."""
    counts = [0] * n_bins
    n = 0
    for s in scores:
        idx = min(max(int(s * n_bins), 0), n_bins - 1)
        counts[idx] += 1
        n += 1
    if n == 0:
        return [0.0] * n_bins
    return [c / n for c in counts]


def psi(reference: Sequence[float], current: Sequence[float], *, eps: float = 1e-4) -> float:
    """Population stability index between two proportion histograms of equal length.

    `eps` floors empty bins so a bin present in one distribution and absent in the other
    contributes a large, finite penalty rather than an infinity.
    """
    if len(reference) != len(current):
        raise ValueError("histograms must have the same number of bins")
    total = 0.0
    for r, c in zip(reference, current, strict=True):
        r_ = max(r, eps)
        c_ = max(c, eps)
        total += (c_ - r_) * math.log(c_ / r_)
    return total


def ks_statistic(reference: Sequence[float], current: Sequence[float]) -> float:
    """Two-sample Kolmogorov-Smirnov D: the largest gap between the two empirical CDFs."""
    a = sorted(reference)
    b = sorted(current)
    if not a or not b:
        return 0.0
    i = j = 0
    d = 0.0
    na, nb = len(a), len(b)
    # Walk both sorted samples by DISTINCT value, advancing every pointer that sits on the
    # current value before measuring the gap. Advancing one side at a time on ties (the
    # first version) reports D=1.0 for a sample compared with itself -- caught by the test
    # that asserts KS(same, same) == 0.
    while i < na and j < nb:
        v = min(a[i], b[j])
        while i < na and a[i] == v:
            i += 1
        while j < nb and b[j] == v:
            j += 1
        d = max(d, abs(i / na - j / nb))
    return d


@dataclass
class ReferenceScores:
    """The calibration-split score distribution, published beside its certificate."""

    schema_id: str
    certificate_id: str | None
    normalisation_spec_hash: str
    split_manifest_hash: str
    scores: list[float]
    histogram: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.scores = sorted(float(s) for s in self.scores)
        if not self.histogram:
            self.histogram = score_histogram(self.scores)

    @property
    def n(self) -> int:
        return len(self.scores)

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_id": self.schema_id,
            "certificate_id": self.certificate_id,
            "normalisation_spec_hash": self.normalisation_spec_hash,
            "split_manifest_hash": self.split_manifest_hash,
            "n": self.n,
            "n_bins": len(self.histogram),
            "histogram": self.histogram,
            "scores": self.scores,
        }

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.as_dict(), indent=2), encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: str | Path) -> ReferenceScores:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            schema_id=d["schema_id"],
            certificate_id=d.get("certificate_id"),
            normalisation_spec_hash=d["normalisation_spec_hash"],
            split_manifest_hash=d.get("split_manifest_hash", ""),
            scores=d["scores"],
            histogram=d.get("histogram") or [],
        )


@dataclass(frozen=True)
class DriftVerdict:
    verdict: Verdict
    psi: float
    ks: float
    n_reference: int
    n_current: int
    psi_warn: float = PSI_WARN
    psi_shifted: float = PSI_SHIFTED
    detail: str = ""

    @property
    def certificate_applies(self) -> bool:
        """The only question a caller should act on. `inconclusive` is NOT a pass."""
        return self.verdict in ("stable", "moderate_shift")

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "certificate_applies": self.certificate_applies,
            "psi": round(self.psi, 4),
            "ks": round(self.ks, 4),
            "n_reference": self.n_reference,
            "n_current": self.n_current,
            "psi_warn": self.psi_warn,
            "psi_shifted": self.psi_shifted,
            "detail": self.detail,
            "note": (
                "PSI/KS are distribution-free heuristics with pre-registered conventional "
                "thresholds, not a guarantee. 'shifted' means: do not apply the certificate to "
                "this batch; route it to review and re-calibrate on labelled samples of it."
            ),
        }


def assess_drift(
    reference: ReferenceScores | Sequence[float],
    current: Sequence[float],
    *,
    psi_warn: float = PSI_WARN,
    psi_shifted: float = PSI_SHIFTED,
    min_scores: int = MIN_SCORES,
) -> DriftVerdict:
    """Compare a live batch's fused scores to the calibration reference.

    Thresholds are parameters only so tests can exercise the boundaries; production callers
    should leave the pre-registered defaults alone -- a threshold chosen after seeing a batch
    is exactly the selection this module exists to prevent.
    """
    ref_scores = list(reference.scores) if isinstance(reference, ReferenceScores) else list(
        reference)
    cur_scores = [float(s) for s in current]
    n_ref, n_cur = len(ref_scores), len(cur_scores)

    if n_ref < min_scores or n_cur < min_scores:
        return DriftVerdict(
            verdict="inconclusive", psi=float("nan"), ks=float("nan"),
            n_reference=n_ref, n_current=n_cur, psi_warn=psi_warn, psi_shifted=psi_shifted,
            detail=(
                f"need >= {min_scores} scores on both sides to judge drift "
                f"(reference {n_ref}, current {n_cur}); treat the certificate as NOT applying "
                f"until enough of this batch has been scored"
            ),
        )

    ref_hist = (reference.histogram if isinstance(reference, ReferenceScores)
                else score_histogram(ref_scores))
    cur_hist = score_histogram(cur_scores, n_bins=len(ref_hist))
    value = psi(ref_hist, cur_hist)
    ks = ks_statistic(ref_scores, cur_scores)

    if value >= psi_shifted:
        verdict: Verdict = "shifted"
        detail = (
            f"PSI {value:.3f} >= {psi_shifted}: the score distribution of this batch is "
            f"materially different from the one the certificate was calibrated on. Do not "
            f"auto-accept from it under this certificate; route to review and re-calibrate."
        )
    elif value >= psi_warn:
        verdict = "moderate_shift"
        detail = (
            f"PSI {value:.3f} in [{psi_warn}, {psi_shifted}): moderate shift. The certificate "
            f"still applies, but label a sample of this batch and re-check the observed risk."
        )
    else:
        verdict = "stable"
        detail = f"PSI {value:.3f} < {psi_warn}: consistent with the calibration population."
    return DriftVerdict(
        verdict=verdict, psi=value, ks=ks, n_reference=n_ref, n_current=n_cur,
        psi_warn=psi_warn, psi_shifted=psi_shifted, detail=detail,
    )
