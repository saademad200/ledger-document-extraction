# Accuracy report — cord (test)

`cord-test-0d4c8be2` · 2026-08-25T15:19:18.961718+00:00

## Headline

**UNCERTIFIED.** No calibration certificate was issued for this run.

Refused because:

- **tie_mass** — only 60 distinct score values across 362 fields (need >= 181); a collapsed score distribution destroys threshold calibration silently
- **calibration_size** — 17 calibration documents (need >= 30)

> An uncertified run makes no error-rate guarantee. Every extracted value is a suggestion for human review. This state is reported rather than papered over with a default threshold.

## Extraction accuracy

| Metric | Value |
|---|---|
| Field exact match (all fields) | 83.8% |
| Field exact match (scalar) | 90.0% |
| Field exact match (line items) | 80.4% |
| **False-invention rate** (on absent fields) | 21.9% (n=279) |
| &nbsp;&nbsp;↳ line_item | 33.7% (61 of 181) |
| &nbsp;&nbsp;↳ scalar | 0.0% (0 of 98) |
| Validated-but-wrong rate | 17.8% (n=129) |
| Expected calibration error | 0.1070 |
| Fields scored | 684 |
| Documents | 40 |

> Scalar fields and line-item cells are reported **separately** and never averaged. A receipt with 6 scalar fields and 30 table cells is 83% line items by count, so one number over both would describe the table and be read as describing the header.

## Per field

| Field | Precision | Recall | F1 | Support |
|---|---|---|---|---|
| `cash_price` | 91.3% | 91.3% | 91.3% | 23 |
| `change_price` | 87.0% | 87.0% | 87.0% | 23 |
| `line_items[].line_total` | 76.9% | 84.3% | 80.5% | 83 |
| `line_items[].name` | 66.7% | 89.2% | 76.3% | 83 |
| `line_items[].quantity` | 73.8% | 96.2% | 83.5% | 79 |
| `line_items[].unit_price` | 89.5% | 94.4% | 91.9% | 18 |
| `service_price` | 75.0% | 75.0% | 75.0% | 4 |
| `subtotal_price` | 76.7% | 74.2% | 75.4% | 31 |
| `tax_price` | 71.4% | 71.4% | 71.4% | 21 |
| `total_price` | 90.0% | 90.0% | 90.0% | 40 |

## Cost and throughput

| Metric | Value |
|---|---|
| Cost / 1,000 documents | $44.09 |
| Total cost this run | $1.7634 |
| Tokens (all four usage fields) | 490,637 |
| Wall time | 1.6s |
| Cache hits | 0 |

## Pre-registered kill criteria

| # | Criterion | Observed | Status |
|---|---|---|---|
| K1 | field exact match on clean native-text documents < 70% | 0.8377 | 🟢 clear |
| K2 | certified coverage at alpha=0.05 < 0.30 | not evaluated (uncertified run) | ⚪ not evaluated |
| K3 | observed selective risk on test exceeds alpha | not evaluated (uncertified run) | ⚪ not evaluated |
| K4 | false-invention rate on absent fields > 5% | 0.2186 | 🔴 TRIPPED |
| K5 | fails to beat free OCR + rules on the hard-case corpus | external — see scripts/head_to_head.py | ⚪ not evaluated |
| K6 | validated-but-wrong rate > 10% | 0.1783 | 🔴 TRIPPED |
| K7 | cost/1000 docs exceeds a paid per-page OCR baseline | external — see reported as cost_per_1000_docs; compare against the vendor's rate card | ⚪ not evaluated |

> 🔴 **Release blocked** by K4. These were registered before the first measurement.

## Provenance

| Property | Value |
|---|---|
| Corpus | `cord` (test split) |
| Schema | `cord_receipt.v1` @ `e1736030291e0ddb` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `c4affa3d33e9e26f` |
| Split manifest hash | `f9e5130d327a0c55` |
| Threshold source | derived_in_sample |
| Sampling control | `none` |

> `sampling_control: none` is not an oversight. The subscription backend exposes no temperature or seed, so this run is **not** deterministic. Reproducibility comes from the content-addressed transcript cache, and saying otherwise would claim control we do not have.

## Notes

- No certificate was issued, so coverage and selective-risk numbers are not guarantees. Kill criteria K2 and K3 were not evaluated.
