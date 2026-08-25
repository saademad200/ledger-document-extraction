# Accuracy report — cord (test)

`cord-test-c0d4c0d8` · 2026-08-25T17:38:48.746936+00:00

## Headline

**UNCERTIFIED.** No calibration certificate was issued for this run.

Refused because:

- **calibration_size** — 17 calibration documents (need >= 30)

> An uncertified run makes no error-rate guarantee. Every extracted value is a suggestion for human review. This state is reported rather than papered over with a default threshold.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 89.9% |
| Field exact match (scalar) | 89.2% |
| Field exact match (line items) | 90.5% |
| **False-invention rate** (on absent fields) | 2.3% (n=171) |
| &nbsp;&nbsp;↳ line_item | 5.5% (4 of 73) |
| &nbsp;&nbsp;↳ scalar | 0.0% (0 of 98) |
| Validated-but-wrong rate | 20.0% (n=130) |
| Expected calibration error | 0.1252 |
| Fields scored | 576 |
| Documents | 40 |

> Scalar fields and line-item cells are reported **separately** and never averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items by count, so one number over both would describe the table and be read as describing the header.

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `cash_price` | 91.3% | 91.3% | 91.3% | 23 |
| `change_price` | 91.3% | 91.3% | 91.3% | 23 |
| `line_items[].line_total` | 81.9% | 81.9% | 81.9% | 83 |
| `line_items[].name` | 90.4% | 90.4% | 90.4% | 83 |
| `line_items[].quantity` | 95.0% | 96.2% | 95.6% | 79 |
| `line_items[].unit_price` | 84.2% | 88.9% | 86.5% | 18 |
| `service_price` | 75.0% | 75.0% | 75.0% | 4 |
| `subtotal_price` | 74.2% | 74.2% | 74.2% | 31 |
| `tax_price` | 66.7% | 66.7% | 66.7% | 21 |
| `total_price` | 85.0% | 85.0% | 85.0% | 40 |

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $51.35 |
| Total cost this run | $2.0542 |
| Tokens (all four usage fields) | 564,231 |
| Wall time | 1147.1s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.8993 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | not evaluated (uncertified run) | ⚪ not evaluated |
| K3 | observed selective risk on test exceeds alpha | not evaluated (uncertified run) | ⚪ not evaluated |
| K4 | false-invention rate on absent fields > 5% | 0.0234 | 🟢 clear |
| K5 | fails to beat free OCR + rules on the hard-case corpus | external — see scripts/head_to_head.py | ⚪ not evaluated |
| K6 | validated-but-wrong rate > 10% | 0.2000 | 🔴 TRIPPED |
| K7 | cost/1000 docs exceeds a paid per-page OCR baseline | external — see reported as cost_per_1000_docs; compare against the vendor's rate card | ⚪ not evaluated |

## Provenance

| Property | Value |
|---|---|
| Corpus | `cord` (test split) |
| Schema | `cord_receipt.v2` @ `aa26eb8a5dc0f9a5` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `c4affa3d33e9e26f` |
| Split manifest hash | `f9e5130d327a0c55` |
| Threshold source | derived_in_sample |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- No certificate was issued, so coverage and selective-risk numbers are not guarantees. Kill criteria K2 and K3 were not evaluated.
