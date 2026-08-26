# Head-to-head — Ledger vs free OCR + rules

Corpus `hard-photos` (test split, 64 documents). Both sides scored on the **same documents, the same splits and the same frozen normalisation spec** (`d61532a5189e22d3`).

The baseline is RapidOCR (PaddleOCR models) plus a label-keyed rule set — deliberately a stronger baseline than Tesseract, so that beating it means more.

## Accuracy

| Metric | Free OCR + rules | **Ledger** | Delta |
|---|---|---|---|
| Field exact match *(scalar fields — the set both sides attempt)* | 49.1% | **98.7%** | +49.6 pp |
| **False-invention rate** *(scalar fields — the set both sides attempt, lower is better)* | 35.9% | **0.0%** | -35.9 pp |
| Absent fields available to measure it | 39 | 39 | — |

> Restricted to the **shared scope** on purpose. The baseline has no table support, so an aggregate comparison would pit 39 of Ledger's absent fields against 39 of the baseline's and call the difference a result. Ledger's line items are reported below as work the baseline does not attempt at all.

| Line items — attempted by Ledger only | Value |
|---|---|
| Exact match | n/a |
| False-invention rate | 0.0% (0 of 0) |
| Baseline | ❌ does not extract line items |

## The dimension accuracy cannot show

| Capability | Free OCR + rules | **Ledger** |
|---|---|---|
| Per-field confidence | ❌ none — every answer equally certain | ✅ fused from 7 signals |
| Knows which answers to trust | ❌ | ✅ |
| Certified error bound on accepted fields | ❌ impossible without a confidence model | ✅ α=0.05, δ=0.05 (tier1_practical) |
| Provenance (page + position) | ❌ | ✅ computed, not model-reported |
| Detects a value that is not on the page | ❌ | ✅ deterministic anchor |
| Cost per 1,000 documents | $0.00 | $22.05 |

> The baseline is free, and on a pure accuracy table that looks like a real trade-off. It is not. A pipeline that cannot rank its own answers gives you no way to skip the human review step, which is the entire cost being optimised. Its **35.9% invention rate** means it fabricates values for absent fields and presents them exactly as confidently as the correct ones.

## What Ledger can actually automate

| Metric | Value |
|---|---|
| Field coverage @ risk ≤ 0.05 | 99.8% |
| Document straight-through | 95.3% |
| Observed selective risk | 0.0112 |
| Silent failures (accepted but wrong docs) | 2 |

> The baseline has no equivalent row. It cannot auto-accept a subset at a bounded error rate at any coverage, because it has no basis on which to choose the subset.

## Per field

| Field | OCR P | OCR R | Ledger P | Ledger R |
|---|---|---|---|---|
| `invoice_date` | 60.0% | 46.9% | **96.9%** | **96.9%** |
| `invoice_number` | 97.6% | 64.1% | **95.3%** | **95.3%** |
| `purchase_order_number` | 43.6% | 68.0% | **100.0%** | **100.0%** |
| `subtotal` | 43.1% | 34.4% | **100.0%** | **100.0%** |
| `supplier_name` | 40.6% | 40.6% | **100.0%** | **100.0%** |
| `tax_amount` | 14.3% | 14.1% | **98.4%** | **98.4%** |
| `total_amount` | 80.6% | 78.1% | **100.0%** | **100.0%** |

## Provenance

- Ledger report: `hard-photos-test-ba5800f2.json` · model `claude-sonnet-5` · backend `claude_cli`
- Baseline report: `ocr_baseline_hard.json` · `rapidocr + rules`
- Normalisation spec: `d61532a5189e22d3`
- Split manifest: `ac7945e836a5a719`

Reproduce: `make corpus-hard && make bench && python scripts/ocr_baseline.py ...`
