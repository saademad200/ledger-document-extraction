# Calibration report — cord (calibration split only)

`cord-calibration-eeda3545` · 2026-12-16T10:38:47.216806+00:00

## Result

**Certificate issued** (`830e9f09a99cf6eb`, tier1_practical): at most 5% of the fields it auto-accepts are expected to be wrong (an expectation bound, not a PAC δ-guarantee; see docs/DECISIONS.md D-29). Threshold 0.9070.

Line-item rows: refused.
- **tie_mass** — only 47 distinct score values across 92 fields (need >= 50); a collapsed score distribution destroys threshold calibration silently
- **no_threshold** — no threshold achieves the target risk on this calibration set
- **tier3_not_reachable** — no threshold certifies at alpha=0.05, delta=0.025 with deff=2.23. Best candidate accepted 65 fields with 8 error(s) -> p=0.986423. It clears the single-threshold bar (<= 0.0125) but NOT the multiplicity-adjusted bar this grid imposes (<= 0.00046296, Holm across 27 candidate thresholds). Tier 3 is out of reach here on multiplicity, not just sample size -- the fix is a pre-registered single-threshold Learn-then-Test (see D-29) and/or more labelled data (a single pre-registered threshold would need about 191 error-free accepted fields). Learn-then-Test (single pre-registered threshold) also declined: p=0.997731 > delta=0.025: cannot reject risk > alpha [lambda*=0.096, thresh accepted=57, errors=8, n_eff=28, p=0.997731 vs delta=0.025]

> This run read the calibration split and nothing else. It makes no accuracy claim; the test split is measured by a separate run.

## Calibration health

| Property | Value |
|---|---|
| Tier | tier1_practical |
| α, δ | 0.05, 0.025 |
| Effective sample size | 77 of 192 fields |
| Distinct score values | 114 |
| Calibration documents | 32 |
| Evidence mix (pages) | {'ocr': 32} |

- ⚠️ Tier 3 (Learn-then-Test) was attempted first and declined on this split: p=0.193711 > delta=0.025: cannot reject risk > alpha [lambda*=0.9378696690393796, thresh accepted=144, errors=0, deff(accepted)=4.5, n_eff=32, p=0.193711 vs delta=0.025]. Tier 1 issued because the caller allowed it (--allow-tier1).
- ⚠️ delta split 2 ways (Bonferroni) because 2 certifications were attempted on the same calibration split; this certificate holds at delta=0.025, and the joint claim across both holds at delta=0.05

## Run record

| Property | Value |
|---|---|
| Started (UTC) | 2026-12-16T10:29:44+00:00 |
| Finished (UTC) | 2026-12-16T10:38:47+00:00 |
| Backend version reported | claude-code 2.1.348 |
| Models reported serving the hunter | claude-sonnet-5 |
| Models reported serving the mapper | claude-haiku-4-5 |
| Calls, cal-fit | 0 from the cache, 78 live |
| Calls, cal-thresh | 0 from the cache, 64 live |

## Provenance

| Property | Value |
|---|---|
| Corpus | `cord` |
| Documents read | 71 |
| Schema | `cord_receipt.v2` @ `cd304ffc8fac8e13` |
| Model | `claude-sonnet-5` |
| Backend | `claude_cli` |
| Normalisation spec hash | `75fa10e0ebd5e84c` |
| Split manifest hash | `a3e00f16920a80fe` |
| Cost this run | $2.9573 |
| Tokens | 914,475 |

## Notes

- Calibration only: the test split was not read, so this report makes no accuracy claim.
