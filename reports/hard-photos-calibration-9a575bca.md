# Calibration report — hard-photos (calibration split only)

`hard-photos-calibration-9a575bca` · 2026-12-16T10:29:18.491576+00:00

## Result

**Certificate issued** (`d6d94d3addcbf2d4`, tier1_practical): at most 5% of the fields it auto-accepts are expected to be wrong (an expectation bound, not a PAC δ-guarantee; see docs/DECISIONS.md D-29). Threshold 0.9545.

> This run read the calibration split and nothing else. It makes no accuracy claim; the test split is measured by a separate run.

## Calibration health

| Property | Value |
|---|---|
| Tier | tier1_practical |
| α, δ | 0.05, 0.05 |
| Effective sample size | 161 of 210 fields |
| Distinct score values | 166 |
| Calibration documents | 30 |
| Evidence mix (pages) | {'ocr': 30} |

- ⚠️ Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.057505 > delta=0.05: cannot reject risk > alpha [lambda*=0.9638682257053051, thresh accepted=196, errors=3, deff(accepted)=1.633, n_eff=120, p=0.057505 vs delta=0.05]. Tier 1 issued because the caller allowed it (--allow-tier1).

## Run record

| Property | Value |
|---|---|
| Started (UTC) | 2026-12-16T10:26:42+00:00 |
| Finished (UTC) | 2026-12-16T10:29:18+00:00 |
| Backend version reported | claude-code 2.1.348 |
| Models reported serving the hunter | claude-sonnet-5 |
| Models reported serving the mapper | claude-haiku-4-5 |
| Calls, cal-fit | 0 from the cache, 64 live |
| Calls, cal-thresh | 0 from the cache, 60 live |

## Provenance

| Property | Value |
|---|---|
| Corpus | `hard-photos` |
| Documents read | 62 |
| Schema | `invoice.v1` @ `7671133a1d64974a` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `75fa10e0ebd5e84c` |
| Split manifest hash | `ac7945e836a5a719` |
| Cost this run | $1.2810 |
| Tokens | 491,231 |

## Notes

- Calibration only: the test split was not read, so this report makes no accuracy claim.
