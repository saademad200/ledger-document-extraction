# Accuracy report — hard-photos (test)

`hard-photos-test-d07670d3` · 2026-09-02T17:35:39.109784+00:00

## Headline

**Certified at α=0.05, δ=0.05 (tier3_rigorous).** With probability ≥ 95%, at most 5% of the auto-accepted fields are wrong — a finite-sample PAC bound.

| Metric | Value | Unit |
|---|---|---|
| **Field coverage @ risk** | 76.6% | fields |
| **Document straight-through** | 48.4% | documents |
| Observed selective risk | 0.0058 | — |
| Accept threshold | 0.9723 | score |
| Silent failures (accepted but wrong docs) | 0 | documents |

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
| Tier | tier3_rigorous |
| Tier 1 (practical, expected risk) | τ=0.9576, coverage 100.0% |
| Tier 3 (rigorous, PAC) | τ=0.9723, coverage 77.6% |
| Measured design effect | 1.64 |
| Effective sample size | 128 of 210 fields |
| Distinct score values | 162 |
| Calibration documents | 30 |

> The gap between Tier 1 and Tier 3 coverage is the price of a real guarantee. Both are published; quoting only Tier 1 would overstate what is certified.

- ⚠️ Tier 3 via Learn-then-Test: threshold pre-selected on the disjoint fit split (165 fit fields accepted, 0 errors) and tested ONCE on this split at delta=0.05 (m=1): 163 accepted, 2 errors, n_eff=99, p=0.038705 <= 0.05. A finite-sample PAC bound: P(risk > alpha) <= delta.

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $22.05 |
| Total cost this run | $1.4114 |
| Tokens (all four usage fields) | 474,710 |
| Wall time | 3.4s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.9866 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | 0.7656 | 🟢 clear |
| K3 | observed selective risk on test exceeds alpha | 0.0058 | 🟢 clear |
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
