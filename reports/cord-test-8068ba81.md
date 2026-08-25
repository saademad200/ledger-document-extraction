# Accuracy report — cord (test)

`cord-test-8068ba81` · 2026-08-25T19:35:34.764314+00:00

## Headline

**UNCERTIFIED.** No calibration certificate was issued for this run.

Refused because:

- **calibration_size** — 17 calibration documents (need >= 30)

> An uncertified run makes no error-rate guarantee. Every extracted value is a suggestion for human review. This state is reported rather than papered over with a default threshold.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 95.5% |
| Field exact match (scalar) | 99.2% |
| Field exact match (line items) | 92.9% |
| **False-invention rate** (on absent fields) | 3.4% (n=175) |
| &nbsp;&nbsp;↳ line_item | 7.8% (6 of 77) |
| &nbsp;&nbsp;↳ scalar | 0.0% (0 of 98) |
| Validated-but-wrong rate | 0.0% (n=137) |
| Expected calibration error | 0.0594 |
| Fields scored | 580 |
| Documents | 40 |

> Scalar fields and line-item cells are reported **separately** and never averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items by count, so one number over both would describe the table and be read as describing the header.

## Line-item rows

| Metric | Value |
|---|---|
| Gold rows | 83 |
| Predicted rows | 84 |
| Matched | 82 |
| **Invented rows** | 2 |
| **Missed rows** | 1 |
| Row precision | 97.6% |
| Row recall | 98.8% |
| Documents with an exact row count | 37 of 40 |

> **Missed rows matter as much as invented ones.** Suppressing invented rows is easy — instruct the model to emit fewer — and it moves the invention rate the right way while quietly dropping real rows. Both are reported so that trade is visible rather than sold as a pure improvement.

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `cash_price` | 100.0% | 100.0% | 100.0% | 23 |
| `change_price` | 100.0% | 100.0% | 100.0% | 23 |
| `line_items[].line_total` | 97.6% | 98.8% | 98.2% | 83 |
| `line_items[].name` | 83.3% | 84.3% | 83.8% | 83 |
| `line_items[].quantity` | 96.2% | 96.2% | 96.2% | 79 |
| `line_items[].unit_price` | 89.5% | 94.4% | 91.9% | 18 |
| `service_price` | 100.0% | 100.0% | 100.0% | 4 |
| `subtotal_price` | 100.0% | 96.8% | 98.4% | 31 |
| `tax_price` | 100.0% | 100.0% | 100.0% | 21 |
| `total_price` | 97.5% | 97.5% | 97.5% | 40 |

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $45.04 |
| Total cost this run | $1.8014 |
| Tokens (all four usage fields) | 529,925 |
| Wall time | 1.2s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.9552 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | not evaluated (uncertified run) | ⚪ not evaluated |
| K3 | observed selective risk on test exceeds alpha | not evaluated (uncertified run) | ⚪ not evaluated |
| K4 | false-invention rate on absent fields > 5% | 0.0343 | 🟢 clear |
| K5 | fails to beat free OCR + rules on the hard-case corpus | external — see scripts/head_to_head.py | ⚪ not evaluated |
| K6 | validated-but-wrong rate > 10% | 0.0000 | 🟢 clear |
| K7 | cost/1000 docs exceeds a paid per-page OCR baseline | external — see reported as cost_per_1000_docs; compare against the vendor's rate card | ⚪ not evaluated |

## Provenance

| Property | Value |
|---|---|
| Corpus | `cord` (test split) |
| Schema | `cord_receipt.v2` @ `def6c486eb7efe61` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `65b1937262d1a89e` |
| Split manifest hash | `f9e5130d327a0c55` |
| Threshold source | derived_in_sample |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- No certificate was issued, so coverage and selective-risk numbers are not guarantees. Kill criteria K2 and K3 were not evaluated.
