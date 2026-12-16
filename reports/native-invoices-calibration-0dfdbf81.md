# Calibration report — native-invoices (calibration split only)

`native-invoices-calibration-0dfdbf81` · 2026-12-16T10:24:41.400882+00:00

## Result

**Certificate issued** (`45823a6451c1d6bd`, tier1_practical): at most 5% of the fields it auto-accepts are expected to be wrong (an expectation bound, not a PAC δ-guarantee; see docs/DECISIONS.md D-29). Threshold 0.6754.

> This run read the calibration split and nothing else. It makes no accuracy claim; the test split is measured by a separate run.

## Calibration health

| Property | Value |
|---|---|
| Tier | tier1_practical |
| α, δ | 0.05, 0.05 |
| Effective sample size | 36 of 252 fields |
| Distinct score values | 130 |
| Calibration documents | 36 |
| Evidence mix (pages) | {'native': 42} |

- ⚠️ Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.157779 > delta=0.05: cannot reject risk > alpha [lambda*=0.6894394530607738, thresh accepted=251, errors=0, deff(accepted)=6.9722, n_eff=36, p=0.157779 vs delta=0.05]. Tier 1 issued because the caller allowed it (--allow-tier1).
- ⚠️ design effect 7.00 exceeds 3.0: errors are strongly clustered within documents; treat coverage as optimistic
- ⚠️ confidence model was NOT fitted (single-class calibration data); scores come from prior weights

## Run record

| Property | Value |
|---|---|
| Started (UTC) | 2026-12-16T10:21:13+00:00 |
| Finished (UTC) | 2026-12-16T10:24:41+00:00 |
| Backend version reported | claude-code 2.1.348 |
| Models reported serving the hunter | claude-sonnet-5 |
| Models reported serving the mapper | claude-haiku-4-5 |
| Calls, cal-fit | 0 from the cache, 70 live |
| Calls, cal-thresh | 0 from the cache, 66 live |

## Provenance

| Property | Value |
|---|---|
| Corpus | `native-invoices` |
| Documents read | 74 |
| Schema | `invoice.v1` @ `7671133a1d64974a` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `75fa10e0ebd5e84c` |
| Split manifest hash | `bbf70019f34cfcca` |
| Cost this run | $2.0448 |
| Tokens | 711,840 |

## Notes

- Calibration only: the test split was not read, so this report makes no accuracy claim.
- Confidence model kept its prior weights: calibration data did not contain both correct and incorrect fields.
