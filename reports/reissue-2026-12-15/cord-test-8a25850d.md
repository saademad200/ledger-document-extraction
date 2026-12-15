# Accuracy report — cord (test)

`cord-test-8a25850d` · 2026-12-15T15:20:22.468107+00:00

## Headline

**Certified at α=0.05 (tier1_practical).** Of the fields auto-accepted, at most 5% are *expected* to be wrong — an expectation bound, not a PAC δ-guarantee (no Tier-3 certificate issued; see docs/DECISIONS.md D-29).

| Metric | Value | Unit |
|---|---|---|
| **Field coverage @ risk** | 99.4% | fields |
| **Document straight-through** | 97.7% | documents |
| Observed selective risk | 0.0270 | — |
| Accept threshold | 0.9183 | score |
| Score calibration error (ECE) | 0.3990 | — |
| Silent failures (accepted but wrong docs) | 2 | documents |

> **The confidence score is a ranking, not a probability.** Conformal thresholding needs only that a higher score means a more likely-correct field, and the bound above holds on that basis. The expected calibration error (ECE) row says how far the score is from a probability -- and it is far enough that a `0.97` must never be read as "97% likely correct". Do not surface the raw score to end users as a probability.

> Field coverage and document straight-through are **different numbers**. A document goes straight through only when *every* required field is accepted **and correct**; reading field coverage as a straight-through rate overstates what a client will actually see.

> ⚠️ **The numbers above cover scalar fields only** (522 of 1482 scored fields). Line-item cells are a separate population with a separate certificate; see the section below. Reading this coverage figure as covering the whole extraction would overstate the guarantee's reach.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 95.7% |
| Field exact match (scalar) | 97.3% |
| Field exact match (line items) | 94.9% |
| **False-invention rate** (on absent fields) | 3.4% (n=413) |
| &nbsp;&nbsp;↳ line_item | 5.5% (11 of 199) |
| &nbsp;&nbsp;↳ scalar | 1.4% (3 of 214) |
| Validated-but-wrong rate | 2.1% (n=292) |
| Expected calibration error | 0.3990 |
| Fields scored | 1482 |
| Documents | 87 |

> Scalar fields and line-item cells are reported **separately** and never averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items by count, so one number over both would describe the table and be read as describing the header.


## Line items — certification

Scored as a **separate population** from scalar fields (240 rows / 960 cells). Table cells and header fields have error rates that differ by roughly an order of magnitude, so one pooled threshold would be wrong for both.

The certified unit is a **row**, correct only when *every* cell in it is correct. Every cell in a row shares that row's confidence, so a per-cell bound would claim an effective sample size larger than the data by a factor of the column count — the tie-mass gate refuses exactly that, and correctly. All-or-nothing is also the claim a client can act on: a row with one wrong cell is a wrong row.

**UNCERTIFIED.** No line-item certificate was issued for this run, so no table row can auto-accept and the figures below are descriptive only. Scalar certification is unaffected — the two are calibrated against separate populations on purpose.

- **tie_mass** — only 46 distinct score values across 92 fields (need >= 50); a collapsed score distribution destroys threshold calibration silently
- **no_threshold** — no threshold achieves the target risk on this calibration set
- **tier3_not_reachable** — no threshold certifies at alpha=0.05, delta=0.025 with deff=1.69. Best candidate accepted 57 fields with 6 error(s) -> p=0.976974. It clears the single-threshold bar (<= 0.0125) but NOT the multiplicity-adjusted bar this grid imposes (<= 0.00048077, Holm across 26 candidate thresholds). Tier 3 is out of reach here on multiplicity, not just sample size -- the fix is a pre-registered single-threshold Learn-then-Test (see D-29) and/or more labelled data (a single pre-registered threshold would need about 145 error-free accepted fields). Learn-then-Test (single pre-registered threshold) also declined: p=0.961259 > delta=0.025: cannot reject risk > alpha [lambda*=0.1, thresh accepted=56, errors=6, n_eff=26, p=0.961259 vs delta=0.025]

Rows fully correct 84.2% (240 rows); cell exact match 94.9% (960 cells).

> A column shift is invisible to every signal behind these numbers: shift one column by one and every value is still present, still findable on the page, and still arithmetically consistent. Row matching catches it in *scoring*; nothing catches it at *inference* time.
## Line-item rows

| Metric | Value |
|---|---|
| Gold rows | 237 |
| Predicted rows | 238 |
| Matched | 235 |
| **Invented rows** | 3 |
| **Missed rows** | 2 |
| Row precision | 98.7% |
| Row recall | 99.2% |
| Documents with an exact row count | 84 of 87 |

> **Missed rows matter as much as invented ones.** Suppressing invented rows is easy — instruct the model to emit fewer — and it moves the invention rate the right way while quietly dropping real rows. Both are reported so that trade is visible rather than sold as a pure improvement.

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `cash_price` | 96.4% | 96.4% | 96.4% | 55 |
| `change_price` | 100.0% | 100.0% | 100.0% | 53 |
| `line_items[].line_total` | 98.3% | 98.7% | 98.5% | 237 |
| `line_items[].name` | 86.1% | 86.9% | 86.5% | 236 |
| `line_items[].quantity` | 98.2% | 98.6% | 98.4% | 219 |
| `line_items[].unit_price` | 97.1% | 98.6% | 97.8% | 69 |
| `service_price` | 75.0% | 90.0% | 81.8% | 10 |
| `subtotal_price` | 96.8% | 93.8% | 95.3% | 65 |
| `tax_price` | 100.0% | 94.9% | 97.4% | 39 |
| `total_price` | 98.8% | 97.7% | 98.2% | 86 |

## Calibration health

| Property | Value |
|---|---|
| Tier | tier1_practical |
| Tier 1 (practical, expected risk) | τ=0.9183, coverage 100.0% |
| Tier 3 (rigorous, PAC) | τ=n/a, coverage n/a |
| Measured design effect | 2.50 |
| Effective sample size | 77 of 192 fields |
| Distinct score values | 112 |
| Calibration documents | 32 |

> The gap between Tier 1 and Tier 3 coverage is the price of a real guarantee. Both are published; quoting only Tier 1 would overstate what is certified.

- ⚠️ Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.193711 > delta=0.025: cannot reject risk > alpha [lambda*=0.9442820210630846, thresh accepted=143, errors=0, deff(accepted)=4.4688, n_eff=32, p=0.193711 vs delta=0.025]. Tier 1 issued because the caller allowed it (--allow-tier1).
- ⚠️ delta split 2 ways (Bonferroni) because 2 certifications were attempted on the same calibration split; this certificate holds at delta=0.025, and the joint claim across both holds at delta=0.05
- ⚠️ 71 of 71 successful calibration hunter calls did not report which model served them (transcripts cached before Ledger 0.1.1 recorded only the requested id); this certificate therefore binds the requested model id only and cannot pin the served model
- ⚠️ 71 of 71 successful calibration mapper calls did not report which model served them (transcripts cached before Ledger 0.1.1 recorded only the requested id); this certificate therefore binds the requested model id only and cannot pin the served model

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $49.31 |
| Total cost this run | $4.2901 |
| Tokens (all four usage fields) | 1,208,717 |
| Wall time | 0.9s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.9575 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | 0.9943 | 🟢 clear |
| K3 | observed selective risk on test exceeds alpha | 0.0270 | 🟢 clear |
| K4 | false-invention rate on absent fields > 5% | 0.0339 | 🟢 clear |
| K5 | fails to beat free OCR + rules on the hard-case corpus | external — see scripts/head_to_head.py | ⚪ not evaluated |
| K6 | validated-but-wrong rate > 10% | 0.0205 | 🟢 clear |
| K7 | cost/1000 docs exceeds a paid per-page OCR baseline | external — see reported as cost_per_1000_docs; compare against the vendor's rate card | ⚪ not evaluated |
| K8 | false-invention rate > 5% in ANY field class (K4 per class) | 0.0553 (line_item: 11 of 199) | 🔴 TRIPPED |

> 🔴 **Release blocked** by K8. These were registered before the first measurement.

## Provenance

| Property | Value |
|---|---|
| Corpus | `cord` (test split) |
| Schema | `cord_receipt.v2` @ `cd304ffc8fac8e13` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `75fa10e0ebd5e84c` |
| Split manifest hash | `a3e00f16920a80fe` |
| Threshold source | external_calibration |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- Line-item cells did NOT certify; their coverage and selective-risk figures are descriptive only. Scalar certification is unaffected -- the two are calibrated against separate populations on purpose.
