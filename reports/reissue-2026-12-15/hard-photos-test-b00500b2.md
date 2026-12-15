# Accuracy report — hard-photos (test)

`hard-photos-test-b00500b2` · 2026-12-15T15:20:21.412553+00:00

## Headline

**Certified at α=0.05 (tier1_practical).** Of the fields auto-accepted, at most 5% are *expected* to be wrong — an expectation bound, not a PAC δ-guarantee (no Tier-3 certificate issued; see docs/DECISIONS.md D-29).

| Metric | Value | Unit |
|---|---|---|
| **Field coverage @ risk** | 99.8% | fields |
| **Document straight-through** | 93.8% | documents |
| Observed selective risk | 0.0134 | — |
| Accept threshold | 0.9592 | score |
| Score calibration error (ECE) | 0.0107 | — |
| Silent failures (accepted but wrong docs) | 3 | documents |

> **The confidence score is a ranking, not a probability.** Conformal thresholding needs only that a higher score means a more likely-correct field, and the bound above holds on that basis. The expected calibration error (ECE) row says how far the score is from a probability -- and it is far enough that a `0.97` must never be read as "97% likely correct". Do not surface the raw score to end users as a probability.

> Field coverage and document straight-through are **different numbers**. A document goes straight through only when *every* required field is accepted **and correct**; reading field coverage as a straight-through rate overstates what a client will actually see.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 98.7% |
| Field exact match (scalar) | 98.7% |
| **False-invention rate** (on absent fields) | 0.0% (n=39) |
| &nbsp;&nbsp;↳ scalar | 0.0% (0 of 39) |
| Validated-but-wrong rate | 0.8% (n=252) |
| Expected calibration error | 0.0107 |
| Fields scored | 448 |
| Documents | 64 |

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `invoice_date` | 96.9% | 96.9% | 96.9% | 64 |
| `invoice_number` | 95.3% | 95.3% | 95.3% | 64 |
| `purchase_order_number` | 100.0% | 100.0% | 100.0% | 25 |
| `subtotal` | 100.0% | 100.0% | 100.0% | 64 |
| `supplier_name` | 100.0% | 100.0% | 100.0% | 64 |
| `tax_amount` | 98.4% | 98.4% | 98.4% | 64 |
| `total_amount` | 100.0% | 100.0% | 100.0% | 64 |

## Calibration health

| Property | Value |
|---|---|
| Tier | tier1_practical |
| Tier 1 (practical, expected risk) | τ=0.9592, coverage 100.0% |
| Tier 3 (rigorous, PAC) | τ=n/a, coverage n/a |
| Measured design effect | 1.64 |
| Effective sample size | 128 of 210 fields |
| Distinct score values | 165 |
| Calibration documents | 30 |

> The gap between Tier 1 and Tier 3 coverage is the price of a real guarantee. Both are published; quoting only Tier 1 would overstate what is certified.

- ⚠️ Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.069950 > delta=0.05: cannot reject risk > alpha [lambda*=0.9683269907438794, thresh accepted=172, errors=2, deff(accepted)=2.019, n_eff=85, p=0.06995 vs delta=0.05]. Tier 1 issued because the caller allowed it (--allow-tier1).
- ⚠️ 62 of 62 successful calibration hunter calls did not report which model served them (transcripts cached before Ledger 0.1.1 recorded only the requested id); this certificate therefore binds the requested model id only and cannot pin the served model
- ⚠️ 62 of 62 successful calibration mapper calls did not report which model served them (transcripts cached before Ledger 0.1.1 recorded only the requested id); this certificate therefore binds the requested model id only and cannot pin the served model

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $22.05 |
| Total cost this run | $1.4114 |
| Tokens (all four usage fields) | 474,710 |
| Wall time | 0.6s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.9866 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | 0.9978 | 🟢 clear |
| K3 | observed selective risk on test exceeds alpha | 0.0134 | 🟢 clear |
| K4 | false-invention rate on absent fields > 5% | 0.0000 | 🟢 clear |
| K5 | fails to beat free OCR + rules on the hard-case corpus | external — see scripts/head_to_head.py | ⚪ not evaluated |
| K6 | validated-but-wrong rate > 10% | 0.0079 | 🟢 clear |
| K7 | cost/1000 docs exceeds a paid per-page OCR baseline | external — see reported as cost_per_1000_docs; compare against the vendor's rate card | ⚪ not evaluated |
| K8 | false-invention rate > 5% in ANY field class (K4 per class) | 0.0000 (scalar: 0 of 39) | 🟢 clear |

## Provenance

| Property | Value |
|---|---|
| Corpus | `hard-photos` (test split) |
| Schema | `invoice.v1` @ `7671133a1d64974a` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `75fa10e0ebd5e84c` |
| Split manifest hash | `ac7945e836a5a719` |
| Threshold source | external_calibration |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.
