"""Monte-Carlo validity of the shipped certification procedure, through its public entry
point, in the regimes an independent audit showed the first implementation failing in
(docs/elevation/ltt-validity-audit.md, D-34).

Each regime places the TRUE selective risk among accepted fields at the boundary alpha, so a
valid level-delta procedure may certify Tier-3 in at most ~delta of trials. The regimes are the
ones that broke the shipped code: iid at the boundary, clustered-by-document, error correlation
concentrated among high-confidence fields (the split-wide design effect is diluted there), and
rare wholly-wrong confident documents (the product's own threat model: a photo read confidently
and wrongly throughout). The first implementation false-certified 17% of the time in the last
regime; the corrected one must stay within delta plus two binomial standard deviations.

Marked slow (~30 s): run in CI as its own step, and locally with `pytest -m slow`.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable

import pytest

from ledger.calibrate import calibrate
from ledger.metrics import FieldOutcome

ALPHA = 0.05
DELTA = 0.05
N_DOCS = 30
PER_DOC = 7
TRIALS = 400

# is_wrong(rng, confidence, doc_is_bad) -> bool ; bad_prob -> P(document is bad)
Regime = tuple[Callable[[random.Random, float, bool], bool], float]


def _iid_boundary(rng: random.Random, c: float, bad: bool) -> bool:
    return rng.random() < ALPHA


def _clustered(rng: random.Random, c: float, bad: bool) -> bool:
    # good documents 2% wrong, bad ones 26%; P(bad)=1/8 -> marginal 0.05 at every confidence
    return rng.random() < (0.26 if bad else 0.02)


def _diluted_deff(rng: random.Random, c: float, bad: bool) -> bool:
    # low-confidence fields carry iid 30% noise everywhere; high-confidence fields are wrong
    # only in bad documents (40%), P(bad)=1/8 -> risk among accepted = 0.05
    if c < 0.7:
        return rng.random() < 0.30
    return bad and rng.random() < 0.40


def _rare_bad_documents(rng: random.Random, c: float, bad: bool) -> bool:
    # a bad document has EVERY high-confidence field wrong; P(bad)=0.05 = risk among accepted
    if c < 0.7:
        return rng.random() < 0.30
    return bad


REGIMES: dict[str, Regime] = {
    "iid_boundary": (_iid_boundary, 0.0),
    "clustered_by_document": (_clustered, 1 / 8),
    "diluted_design_effect": (_diluted_deff, 1 / 8),
    "rare_bad_documents": (_rare_bad_documents, 0.05),
}


def _split(rng: random.Random, regime: Regime, prefix: str) -> list[FieldOutcome]:
    is_wrong, bad_prob = regime
    out: list[FieldOutcome] = []
    for d in range(N_DOCS):
        bad = rng.random() < bad_prob
        for j in range(PER_DOC):
            c = round(rng.uniform(0.4, 0.999), 4)
            out.append(FieldOutcome(
                doc_id=f"{prefix}{d}", field_name=f"f{j}", predicted="x", gold="x",
                correct=not is_wrong(rng, c, bad), confidence=c,
                gold_present=True, predicted_present=True))
    return out


def _false_certification_rate(name: str, seed: int) -> tuple[float, int]:
    regime = REGIMES[name]
    rng = random.Random(seed)
    n_cert = 0
    for _ in range(TRIALS):
        fit = _split(rng, regime, "f")
        thresh = _split(rng, regime, "t")
        cert, _ = calibrate(
            thresh, fit_outcomes=fit, schema_id="mc", schema_version="v", corpus_name="mc",
            normalisation_spec_hash="h", split_manifest_hash="m", model="m", backend="b",
            alpha=ALPHA, delta=DELTA, prefer_tier="tier3_rigorous", allow_tier1_fallback=False,
        )
        if cert is not None and cert.tier == "tier3_rigorous":
            n_cert += 1
    return n_cert / TRIALS, n_cert


@pytest.mark.slow
@pytest.mark.parametrize("name", list(REGIMES))
def test_false_certification_rate_is_within_delta(name: str) -> None:
    rate, n_cert = _false_certification_rate(name, seed=hash(name) % 10_000)
    bound = DELTA + 2 * math.sqrt(DELTA * (1 - DELTA) / TRIALS)
    assert rate <= bound, (
        f"{name}: Tier-3 issued in {n_cert}/{TRIALS} trials ({rate:.3f}) with true risk at "
        f"alpha; a level-{DELTA} procedure may not exceed {bound:.3f}"
    )


def _good(rng: random.Random, c: float, bad: bool) -> bool:
    return rng.random() < 0.005  # true risk 0.5% everywhere: an easily certifiable regime


@pytest.mark.slow
def test_the_harness_is_not_vacuous_power_in_a_clearly_good_regime() -> None:
    """A validity check that passes because the procedure never certifies anything would be
    worthless; in a regime with true risk a tenth of alpha it must certify most of the time."""
    REGIMES["_good"] = (_good, 0.0)
    try:
        rate, _ = _false_certification_rate("_good", seed=7)
    finally:
        del REGIMES["_good"]
    assert rate >= 0.5, rate
