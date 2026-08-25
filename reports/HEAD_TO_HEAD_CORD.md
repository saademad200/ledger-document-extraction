# Head-to-head — Ledger vs free OCR + rules

Corpus `cord` (test split, 40 documents). Both sides scored on the **same documents, the same splits and the same frozen normalisation spec** (`65b1937262d1a89e`).

The baseline is RapidOCR (PaddleOCR models) plus a label-keyed rule set — deliberately a stronger baseline than Tesseract, so that beating it means more.

## Accuracy

| Metric | Free OCR + rules | **Ledger** | Delta |
|---|---|---|---|
| Field exact match *(scalar fields — the set both sides attempt)* | 67.1% | **99.2%** | +32.1 pp |
| **False-invention rate** *(scalar fields — the set both sides attempt, lower is better)* | 3.1% | **0.0%** | -3.1 pp |
| Absent fields available to measure it | 98 | 98 | — |

> Restricted to the **shared scope** on purpose. The baseline has no table support, so an aggregate comparison would pit 175 of Ledger's absent fields against 98 of the baseline's and call the difference a result. Ledger's line items are reported below as work the baseline does not attempt at all.

| Line items — attempted by Ledger only | Value |
|---|---|
| Exact match | 92.9% |
| False-invention rate | 7.8% (6 of 77) |
| Baseline | ❌ does not extract line items |

## The dimension accuracy cannot show

| Capability | Free OCR + rules | **Ledger** |
|---|---|---|
| Per-field confidence | ❌ none — every answer equally certain | ✅ fused from 7 signals |
| Knows which answers to trust | ❌ | ✅ |
| Certified error bound on accepted fields | ❌ impossible without a confidence model | ⚠️ not certified on this run |
| Provenance (page + position) | ❌ | ✅ computed, not model-reported |
| Detects a value that is not on the page | ❌ | ✅ deterministic anchor |
| Cost per 1,000 documents | $0.00 | $45.04 |

> The baseline is free, and on a pure accuracy table that looks like a real trade-off. It is not. A pipeline that cannot rank its own answers gives you no way to skip the human review step, which is the entire cost being optimised. Its **3.1% invention rate** means it fabricates values for absent fields and presents them exactly as confidently as the correct ones.

## Per field

| Field | OCR P | OCR R | Ledger P | Ledger R |
|---|---|---|---|---|
| `cash_price` | 59.1% | 56.5% | **100.0%** | **100.0%** |
| `change_price` | 47.1% | 34.8% | **100.0%** | **100.0%** |
| `line_items[].line_total` | n/a | n/a | **97.6%** | **98.8%** |
| `line_items[].name` | n/a | n/a | **83.3%** | **84.3%** |
| `line_items[].quantity` | n/a | n/a | **96.2%** | **96.2%** |
| `line_items[].unit_price` | n/a | n/a | **89.5%** | **94.4%** |
| `service_price` | 0.0% | 0.0% | **100.0%** | **100.0%** |
| `subtotal_price` | 76.0% | 61.3% | **100.0%** | **96.8%** |
| `tax_price` | 33.3% | 28.6% | **100.0%** | **100.0%** |
| `total_price` | 47.4% | 45.0% | **97.5%** | **97.5%** |

## Provenance

- Ledger report: `cord-test-eed55f4b.json` · model `claude-sonnet-5` · backend `claude_cli`
- Baseline report: `ocr_baseline_cord.json` · `rapidocr + rules`
- Normalisation spec: `65b1937262d1a89e`
- Split manifest: `f9e5130d327a0c55`

Reproduce: `make corpus-hard && make bench && python scripts/ocr_baseline.py ...`
