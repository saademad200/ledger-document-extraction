# Accuracy report — cord (test)

`cord-test-f78bfaf0` · 2026-09-02T17:35:42.458390+00:00

## Headline

**UNCERTIFIED.** No calibration certificate was issued for this run.

Refused because:

- **no_threshold** — no threshold achieves the target risk on this calibration set
- **tier3_not_reachable** — no threshold certifies at alpha=0.05, delta=0.025 with deff=2.50. Best candidate accepted 186 fields with 1 error(s) -> p=0.022467. It clears the single-threshold bar (<= 0.0125) but NOT the multiplicity-adjusted bar this grid imposes (<= 0.00014535, Holm across 86 candidate thresholds). Tier 3 is out of reach here on multiplicity, not just sample size -- the fix is a pre-registered single-threshold Learn-then-Test (see D-29) and/or more labelled data (a single pre-registered threshold would need about 215 error-free accepted fields). Learn-then-Test (single pre-registered threshold) also declined: p=0.080995 > delta=0.025: cannot reject risk > alpha [lambda*=0.9494047334304232, thresh accepted=124, errors=0, n_eff=49, p=0.080995 vs delta=0.025]. Tier 1 would have allowed 0.9173, but is a weaker guarantee

> An uncertified run makes no error-rate guarantee. Every extracted value is a suggestion for human review. This state is reported rather than papered over with a default threshold.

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
| Expected calibration error | 0.3122 |
| Fields scored | 1482 |
| Documents | 87 |

> Scalar fields and line-item cells are reported **separately** and never averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items by count, so one number over both would describe the table and be read as describing the header.


## Line items — certification

Scored as a **separate population** from scalar fields (240 rows / 960 cells). Table cells and header fields have error rates that differ by roughly an order of magnitude, so one pooled threshold would be wrong for both.

The certified unit is a **row**, correct only when *every* cell in it is correct. Every cell in a row shares that row's confidence, so a per-cell bound would claim an effective sample size larger than the data by a factor of the column count — the tie-mass gate refuses exactly that, and correctly. All-or-nothing is also the claim a client can act on: a row with one wrong cell is a wrong row.

**UNCERTIFIED.** No line-item certificate was issued for this run, so no table row can auto-accept and the figures below are descriptive only. Scalar certification is unaffected — the two are calibrated against separate populations on purpose.

- **no_threshold** — no threshold achieves the target risk on this calibration set
- **tier3_not_reachable** — no threshold certifies at alpha=0.05, delta=0.025 with deff=1.69. Best candidate accepted 57 fields with 4 error(s) -> p=0.772807. It clears the single-threshold bar (<= 0.0125) but NOT the multiplicity-adjusted bar this grid imposes (<= 0.00033784, Holm across 37 candidate thresholds). Tier 3 is out of reach here on multiplicity, not just sample size -- the fix is a pre-registered single-threshold Learn-then-Test (see D-29) and/or more labelled data (a single pre-registered threshold would need about 145 error-free accepted fields). Learn-then-Test (single pre-registered threshold) also declined: p=0.973685 > delta=0.025: cannot reject risk > alpha [lambda*=0.291131, thresh accepted=78, errors=8, n_eff=46, p=0.973685 vs delta=0.025]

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

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $49.31 |
| Total cost this run | $4.2901 |
| Tokens (all four usage fields) | 1,208,717 |
| Wall time | 2.9s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.9575 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | not evaluated (uncertified run) | ⚪ not evaluated |
| K3 | observed selective risk on test exceeds alpha | not evaluated (uncertified run) | ⚪ not evaluated |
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
| Threshold source | derived_in_sample |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- No certificate was issued, so coverage and selective-risk numbers are not guarantees. Kill criteria K2 and K3 were not evaluated.
- Line-item cells did NOT certify; their coverage and selective-risk figures are descriptive only. Scalar certification is unaffected -- the two are calibrated against separate populations on purpose.
