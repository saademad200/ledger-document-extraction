# Head-to-head — Ledger vs free OCR + rules

Corpus `cord` (test split, 87 documents). Both sides scored on the **same documents, the same splits and the same frozen normalisation spec** (`75fa10e0ebd5e84c`).

The baseline is RapidOCR (PaddleOCR models) plus a label-keyed rule set — deliberately a stronger baseline than Tesseract, so that beating it means more.

## Accuracy

| Metric | Free OCR + rules | **Ledger** | Delta |
|---|---|---|---|
| Field exact match *(scalar fields — the set both sides attempt)* | 67.0% | **97.3%** | +30.3 pp |
| **False-invention rate** *(scalar fields — the set both sides attempt, lower is better)* | 1.9% | **1.4%** | -0.5 pp |
| Absent fields available to measure it | 214 | 214 | — |

> Restricted to the **shared scope** on purpose. The baseline has no table support, so an aggregate comparison would pit 413 of Ledger's absent fields against 214 of the baseline's and call the difference a result. Ledger's line items are reported below as work the baseline does not attempt at all.

| Line items — attempted by Ledger only | Value |
|---|---|
| Exact match | 94.9% |
| False-invention rate | 5.5% (11 of 199) |
| Baseline | ❌ does not extract line items |

## The dimension accuracy cannot show

| Capability | Free OCR + rules | **Ledger** |
|---|---|---|
| Per-field confidence | ❌ none — every answer equally certain | ✅ fused from 7 signals |
| Knows which answers to trust | ❌ | ✅ |
| Certified error bound on accepted fields | ❌ impossible without a confidence model | ✅ α=0.05, δ=0.025 (tier1_practical) |
| Provenance (page + position) | ❌ | ✅ computed, not model-reported |
| Detects a value that is not on the page | ❌ | ✅ deterministic anchor |
| Cost per 1,000 documents | $0.00 | $49.31 |

> The baseline is free, and on a pure accuracy table that looks like a real trade-off. It is not. A pipeline that cannot rank its own answers gives you no way to skip the human review step, which is the entire cost being optimised. Its **1.9% invention rate** means it fabricates values for absent fields and presents them exactly as confidently as the correct ones.

## What Ledger can actually automate

| Metric | Value |
|---|---|
| Field coverage @ risk ≤ 0.05 | 99.4% |
| Document straight-through | 97.7% |
| Observed selective risk | 0.0270 |
| Silent failures (accepted but wrong docs) | 2 |

> The baseline has no equivalent row. It cannot auto-accept a subset at a bounded error rate at any coverage, because it has no basis on which to choose the subset.

## Per field

| Field | OCR P | OCR R | Ledger P | Ledger R |
|---|---|---|---|---|
| `cash_price` | 62.0% | 56.4% | **96.4%** | **96.4%** |
| `change_price` | 51.3% | 37.7% | **100.0%** | **100.0%** |
| `line_items[].line_total` | n/a | n/a | **98.3%** | **98.7%** |
| `line_items[].name` | n/a | n/a | **86.1%** | **86.9%** |
| `line_items[].quantity` | n/a | n/a | **98.2%** | **98.6%** |
| `line_items[].unit_price` | n/a | n/a | **97.1%** | **98.6%** |
| `service_price` | 14.3% | 10.0% | **75.0%** | **90.0%** |
| `subtotal_price` | 79.2% | 64.6% | **96.8%** | **93.8%** |
| `tax_price` | 24.2% | 20.5% | **100.0%** | **94.9%** |
| `total_price` | 45.0% | 41.9% | **98.8%** | **97.7%** |

## Provenance

- Ledger report: `cord-test-94f80d51.json` · model `claude-sonnet-5` · backend `claude_cli`
- Baseline report: `ocr_baseline_cord.json` · `rapidocr + rules`
- Normalisation spec: `75fa10e0ebd5e84c`
- Split manifest: `a3e00f16920a80fe`

Reproduce: `make corpus-hard && make bench && python scripts/ocr_baseline.py ...`
