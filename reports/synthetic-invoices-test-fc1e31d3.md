# Accuracy report — synthetic-invoices (test)

`synthetic-invoices-test-fc1e31d3` · 2026-08-25T08:02:27.519883+00:00

## Headline

**UNCERTIFIED.** No calibration certificate was issued for this run.

Refused because:

- **tie_mass** — only 99 distinct score values (need >= 200); a collapsed score distribution destroys threshold calibration silently

> An uncertified run makes no error-rate guarantee. Every extracted value is a suggestion for human review. This state is reported rather than papered over with a default threshold.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 100.0% |
| Field exact match (scalar) | 100.0% |
| **False-invention rate** (on absent fields) | 0.0% (n=51) |
| Validated-but-wrong rate | 0.0% (n=337) |
| Expected calibration error | 0.0249 |
| Fields scored | 602 |
| Documents | 86 |

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `invoice_date` | 100.0% | 100.0% | 100.0% | 86 |
| `invoice_number` | 100.0% | 100.0% | 100.0% | 86 |
| `purchase_order_number` | 100.0% | 100.0% | 100.0% | 35 |
| `subtotal` | 100.0% | 100.0% | 100.0% | 86 |
| `supplier_name` | 100.0% | 100.0% | 100.0% | 86 |
| `tax_amount` | 100.0% | 100.0% | 100.0% | 86 |
| `total_amount` | 100.0% | 100.0% | 100.0% | 86 |

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $11.96 |
| Total cost this run | $1.0286 |
| Tokens (all four usage fields) | 505,369 |
| Wall time | 641.0s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 1.0000 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | not evaluated (uncertified run) | ⚪ not evaluated |
| K3 | observed selective risk on test exceeds alpha | not evaluated (uncertified run) | ⚪ not evaluated |
| K4 | false-invention rate on absent fields > 5% | 0.0000 | 🟢 clear |
| K6 | validated-but-wrong rate > 10% | 0.0000 | 🟢 clear |

## Provenance

| Property | Value |
|---|---|
| Corpus | `synthetic-invoices` (test split) |
| Schema | `invoice.v1` @ `7671133a1d64974a` |
| Model | `claude-haiku-4-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `d2d21ff092dcc195` |
| Split manifest hash | `2bb1d2f8434a568b` |
| Threshold source | derived_in_sample |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- Confidence model kept its prior weights: calibration data did not contain both correct and incorrect fields.
- No certificate was issued, so coverage and selective-risk numbers are not guarantees. Kill criteria K2 and K3 were not evaluated.
