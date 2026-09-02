# Independent validity audit — Tier-3 Learn-then-Test (`tier3_ltt_threshold`)

**Scope.** The procedure as SHIPPED in commits `92778dd` + `a49b05a` (`src/ledger/calibrate.py::tier3_ltt_threshold`, `calibrate()`, `src/ledger/bench.py::fit_and_certify`, `src/ledger/corpus.py::calibration_halves`), and the certificate it issued on the photos corpus (`reports/tier3/hard-photos-test-85d66195.json`, re-published as `-d07670d3`). Read-only audit; all simulation code is under this directory (`mc_ltt.py`, `mc_fix.py`, `patched/`). Line numbers refer to the shipped HEAD.

**Note on the working tree.** During the audit an uncommitted patch appeared in `calibrate.py` / `bench.py` (mtime 23:32:27) that addresses three of the findings below (F1 rounding, F3 selection leak, F4 Holm union). My main simulations were started at 23:30:37 and therefore measure the shipped code; a second set (`patched/`) measures the working tree. Findings are stated against what shipped; the patch's effect is reported separately.

---

## Verdict

**NOT VALID as shipped.** The abstract Learn-then-Test construction is sound (one threshold, selected on the fit split, tested once on a document-disjoint split), but the shipped implementation departs from it in four ways, and one of them is the reason the flagship certificate exists at all:

1. **The shipped photos certificate rests on rounding 1.216 effective errors down to 1.** With `deff = 1.6442`, 2 thresh errors deflate to `2/1.6442 = 1.216`; `round()` makes that 1 and gives `p = 0.0387 <= 0.05`. Any non-optimistic treatment of the same numbers refuses: continuous (incomplete-beta) tail `p = 0.0515 > 0.05`; `ceil` gives `p = 0.1225`. The certificate would not have issued under a conservative deflation.
2. **The design effect is estimated on the whole thresh split but applied to the accepted subset.** When confident-wrong documents cluster errors among high-confidence fields while low-confidence errors are spread across documents, the split-wide `deff` is diluted and the test's false-certification rate is several times δ (Monte-Carlo below). This is not fixed by the working-tree patch.
3. **λ* is not a function of the fit split alone**: `calibrate()` estimates `deff` on the thresh split and passes it into the selection loop, so thresh-split labels move λ* (in the simulations, flipping the labels of ONE thresh document moves λ* in a large fraction of trials). The repo's label-leakage test cannot see this because it calls the bare function with `deff=1.0`.
4. **`calibrate()` runs Holm on the same thresh split after an LTT refusal and certifies if either passes.** That is two level-δ tests of the same data; the union is only bounded at 2δ. The Holm rescue fires in ~1% of simulated trials at 30+30 documents, so it is live, not theoretical.

Under field-exchangeability with no clustering (deff ≡ 1) the shipped procedure is a valid level-δ test and my simulations confirm it. Under document clustering — the regime the product explicitly claims to handle — the deflated-binomial is a plug-in approximation whose size depends on the deff estimator, the rounding, and where clustering sits relative to the threshold; it is not a finite-sample-exact bound and must not be described as one.

---

## 1. Trace of the guarantee P(certify | risk(λ*) > α) ≤ δ

### 1.1 What inputs reach the selection step (bench.py → calibrate.py)

`fit_and_certify` (bench.py:422–565):
- `fit_docs, thresh_docs = self.corpus.calibration_halves()` (bench.py:438).
- `fit_run` scored with prior weights; `model.fit(fit_run.signals, fit_run.labels)` once (bench.py:446–448). The model is never refit afterwards — `thresh_run` (bench.py:475) and the test split (bench.py:589–592) are scored by this same object. **Confirmed: no refit after seeing cal_thresh.**
- `fit_rescored` = fit-split scalar outcomes with `confidence = model.score(sig)` (bench.py:465–470), positional zip guarded by a length check.
- `calibrate(scalar_thresh, fit_outcomes=fit_rescored, delta=per_cert_delta, ...)` (bench.py:516–531, 550–552).

`calibrate()` (calibrate.py:556–606):
- `deff = design_effect(outcomes)` where `outcomes` is the **thresh** split (calibrate.py:581).
- `tier3_ltt_threshold(fit_outcomes, outcomes, alpha, delta, deff=deff)` (calibrate.py:594).

`tier3_ltt_threshold` (calibrate.py:339–440):
- Selection loop (calibrate.py:396–406) uses `fit_outcomes` labels **and `deff`** — i.e. a statistic of thresh labels. See F3.
- Test (calibrate.py:422–439) uses thresh accepted count, thresh errors, and `deff`.

So the selection is a function of (fit split, deff(thresh)). The docstring's claim "lambda* is a deterministic function of the fit split alone" (calibrate.py:366) is false for the pipeline as wired.

### 1.2 Split disjointness by document

`calibration_halves` (corpus.py:156–169): `cal` documents partitioned by parity of `int(doc_hash[8:16], 16)`. Disjoint by construction, by document, deterministic. `Corpus.verify()` (corpus.py:185–208) rejects duplicate content hashes and hand-edited split assignments, and `run()` raises on any problem (bench.py:571–576). The hard-photos manifest (320 synthetic invoices `inv-0000…`, cal=62/test=64/train=194) has no two documents with identical gold, so no near-duplicate pair straddles the fit/thresh boundary. **Pass.**

### 1.3 The test statistic under clustering

For fixed (model, λ*) and iid documents, the number of errors among accepted thresh fields is a sum over documents of within-document counts — not Binomial. The shipped remedy is Kish's effective-sample-size heuristic: treat `(k/deff, n/deff)` as a Binomial(n/deff, α) observation. Three things make this an approximation rather than an exact bound:
- `deff` is a noisy estimate from ~30 clusters (`design_effect`, calibrate.py:161–209), plugged into the statistic from the same data being tested. This is not a *selection* leak (nothing is chosen), but the statistic is no longer pivotal; its size must be measured, not asserted.
- `deff` is estimated over **all** thresh fields (p = overall error rate, all documents' error counts), but the hypothesis concerns the **accepted** subset at λ*. The two clusterings differ whenever error correlation depends on confidence. See F2.
- Rounding: `n_eff = int(n/deff)` (floor — conservative) but `k_eff = round(k/deff)` (calibrate.py:424) — **rounds down** whenever the fractional part is < 0.5, and Python's banker's rounding sends exactly .5 to the even integer (`round(0.5) = 0`, so a single error at deff = 2.0 is erased). Rounding k down strictly lowers the p-value. Enumeration: for k = 2 the count is rounded down for every deff in (1.34, 2.0); for k = 1 it is rounded to 0 for every deff ≥ 2.0. The shipped certificate is the k = 2, deff = 1.64 cell. See F1.

`binomial_cdf` (calibrate.py:237–255) is exact and correct (verified against brute force and against an independent incomplete-beta implementation to 6 decimals); the one-sided p-value `P(X ≤ k | n, α)` is the correct sup over the composite null risk > α.

### 1.4 Is the rounding "just a convention"?

No. The deflation itself is a heuristic, so no rounding is *the* right one; but within the heuristic the direction matters, and the shipped code chose the anti-conservative direction on the error count while choosing the conservative direction on the trial count. The honest fractional tail I_{1−α}(n_eff − k_eff, k_eff + 1) evaluated at the shipped numbers is 0.0515: the certificate is a coin that landed on the rounding.

---

## 2. In-sample re-scoring of the fit split

`fit_rescored` is scored by a model fitted on the same fields (bench.py:465–470). This is in-sample and therefore optimistic, and **it cannot invalidate the bound**, for a precise reason: let F be the fit split. The model θ̂ = h(F) and λ* = g(F, deff) are fixed once F (and the nuisance deff) are fixed. Conditional on F, the thresh documents are iid draws independent of F, scored by the fixed function s_θ̂, and the hypothesis H0: risk_θ̂(λ*) > α is a fixed hypothesis about a fixed (θ̂, λ*). The test's rejection probability under H0 is therefore ≤ δ for every F, hence marginally. In-sample optimism only changes *which* λ* is chosen — typically one that is too permissive, which the thresh split then fails — a pure power cost. The certified quantity is the risk of the deployed pair (θ̂, λ*), and the same `model` object scores the test split (bench.py:578–592), so the certified object is the deployed object. **Pass** (modulo F3, which is a different leak).

One robustness note, not a validity one: the shipped positional zip (`zip(fit_scalar, fit_run.signals, strict=True)` behind a length-equality guard) silently pairs the wrong signal with every outcome after any skipped field if lengths happen to agree. That would degrade λ* (power), not the bound. The working-tree patch keys by `(doc_id, field_name)`; that is correct.

---

## 3. The two-certificate δ split

`n_attempted = 2 if thresh_run.row_outcomes else 1`; `per_cert_delta = delta / n_attempted` (bench.py:510–512). Whether row outcomes exist depends on schema tables and document structure, not on which certification passes, so the correction is decided before outcomes are seen — not selective. Each LTT then runs at δ/2 with m = 1; by the union bound the joint claim (both certificates hold) is at δ. **Correct in isolation.** Row confidences come from `_row_confidence(evidence, row_count_agrees)` (engine.py:811) and never touch the fitted model, so passing `fit_run.row_outcomes` un-rescored is on the right scale.

Interaction with F4: as shipped, each certificate is the union of LTT(δ/2) and Holm(δ/2) on the same thresh split, i.e. per-certificate 2·(δ/2) = δ, joint 2δ. The Bonferroni split is therefore consumed by the fallback and the joint claim is only at 2δ. Fixing F4 restores δ.

On the photos run there are no line items, so n_attempted = 1 and δ = 0.05 was used; consistent with the certificate.

---

## 4. The p-minimiser and forking paths into the test split

The rule itself (calibrate.py:396–406) is fixed and label-blind with respect to thresh labels *except via deff* (F3). Only one λ* is tested by LTT. Two other forks exist:
- **F4** — LTT then Holm on the same split, certify if either passes (calibrate.py:594–595). The docstring forbids "trying several lambda* and reporting the one that passed" (calibrate.py:378); `calibrate()` does exactly that one level up.
- **Governance (Low)** — D-31 records that two selection rules (the "edge" rule and the p-minimiser) were both run against the real thresh split and both certified (`reports/tier3/hard-photos-edge-rule-aa024317.json`); the p-minimiser was then chosen "on synthetic evidence". If the choice truly did not depend on the real outcomes this costs nothing, but nothing in the repository evidences a rule freeze *before* the real thresh split was touched. The working-tree patch adds `rule_id = "ltt_pmin_v1"` to the diagnostics, which is the right direction; the freeze should be dated in DECISIONS.md.

An observation on the rule when the fit split has zero errors (the shipped case: 165/0): with k = 0 the p-minimiser reduces to "largest error-free accepted set", i.e. the most permissive threshold of the zero-error region — the boundary, not an interior margin point as D-31 describes. That is a power remark, not a validity one.

---

## 5. Independent Monte-Carlo (my own, not the repo's)

**Setup.** `mc_ltt.py`, `mc_fix.py`, `mc_rare.py` in this directory; `.venv/bin/python` (3.12), pure Python, fixed seeds per regime (in the scripts). Each trial draws a fit split and a thresh split of 30 documents × 7 fields (matching the shipped run: 30 thresh docs, 210 fields), confidences U(0.4, 0.999), and runs the procedures on the *same* data. α = δ = 0.05, `MIN_ACCEPTED_FIELDS = 50`. Intervals are 95% Clopper-Pearson. "Shipped" = `calibrate.py` at HEAD (`92778dd`/`a49b05a`; my main processes imported the module before the working-tree edit landed, and `mc_rare.py` loads the HEAD blob explicitly). "Patched" = the uncommitted working tree.

Columns: `pipe` = `calibrate()` end to end (what a certificate goes through); `bareD` = `tier3_ltt_threshold` alone with the thresh-split deff (isolates the LTT test from the Holm fallback); `holm` = trials where LTT refused and Holm certified; `λ* moved` = fraction of trials where flipping the labels of ONE thresh document changed the selected threshold (a leak indicator; must be 0 for a pre-registered λ*).

### 5.1 Regime A — iid fields (no clustering); true risk ≥ α at every confidence

| regime (3000 trials) | true risk | shipped `pipe` | shipped `bareD` | `holm` | λ* moved |
|---|---|---|---|---|---|
| A1 boundary | 0.050 everywhere | **2.87%** [2.30, 3.53] | 2.23% | 0.63% | 66.9% |
| A2 | 0.060 everywhere | 0.97% [0.65, 1.39] | 0.77% | 0.20% | 66.4% |
| A3 | 0.055 + 0.10(1−c) | 0.47% [0.26, 0.78] | 0.47% | 0.00% | 61.1% |

Under field-exchangeability the test is valid with room to spare (the estimated deff ≥ 1 clamp adds conservatism). The leak indicator is nonetheless far from zero.

### 5.2 Regime B — document clustering (good/bad documents), split-wide deff ≈ true deff

| regime (3000 trials) | true marginal risk | uncorrected (deff=1) | shipped `pipe` | shipped `bareD` | `holm` | λ* moved |
|---|---|---|---|---|---|---|
| B1 good .02 / bad .30, P(bad)=1/7 | 0.060 | 2.23% | **2.27%** [1.76, 2.86] | 1.30% | 0.97% | 72.9% |
| B2 good .02 / bad .26, P(bad)=1/8 (boundary) | 0.050 | 5.67% [4.87, 6.55] | **4.57%** [3.85, 5.38] | 3.33% | 1.23% | 70.4% |
| B3 good .00 / bad .42, P(bad)=1/7 | 0.060 | 6.47% [5.61, 7.41] | **1.53%** [1.12, 2.04] | 1.03% | 0.50% | 76.1% |

Where clustering is uniform across the confidence range, the deflated binomial does its job (B3: uncorrected 6.5% → 1.0%). The Holm fallback adds 0.5–1.2 points on top of LTT in every clustered regime; at the B2 boundary it takes the pipeline from 3.3% to 4.6%.

### 5.3 Regime B4/B5 — clustering concentrated among accepted fields (split-wide deff diluted)

Low-confidence fields (c < 0.7) carry iid 30% error in every document; high-confidence fields are wrong only in "bad" documents. This is the confident-wrong-photo pattern.

| regime (3000 trials) | true risk among accepted | mean deff_hat (split) | shipped `pipe` | continuous tail | patched `pipe` (2000) | deff on accepted subset (1500) |
|---|---|---|---|---|---|---|
| B4 good .00 / bad .40, P(bad)=1/8 (boundary) | 0.050 | 1.22 | **5.73%** [4.93, 6.63] | 5.90% [5.08, 6.80] | 5.75% [4.77, 6.86] | **1.40%** [0.87, 2.13] |
| B5 good .00 / bad .42, P(bad)=1/7 | 0.060 | 1.26 | **2.90%** [2.33, 3.56] | 3.03% | 3.15% | 1.27% |

Pooling my three independent runs of the identical test step at the B4 boundary: 372/6500 = **5.72%** [5.17, 6.31] — above δ. The mechanism is visible in the deff column: the true design effect among accepted fields is ≈ 1.8 (measured 1.79 on the accepted subset), the split-wide estimate is 1.22.

### 5.4 Regime RARE — rare wholly-wrong confident documents (`mc_rare.py`, 2000 trials each)

A "bad" document has **every** high-confidence field wrong (a misread photo); P(bad) = marginal risk among accepted fields; low-confidence fields carry iid 30% noise everywhere so the split-wide error rate is never zero and the zero-error fallback never triggers.

| P(bad) | docs (fit+thresh) | thresh split contains no bad doc | **shipped** `pipe` | shipped `bareD` | **patched** `pipe` | deff on accepted subset + ceil |
|---|---|---|---|---|---|---|
| 0.05 (boundary) | 30+30 | 23.9% | **16.85%** [15.2, 18.6] | 16.85% | **17.40%** [15.8, 19.1] | 1.60% [1.10, 2.25] |
| 0.06 | 30+30 | 15.7% | **11.55%** [10.2, 13.0] | 11.55% | **11.70%** [10.3, 13.2] | 1.10% [0.69, 1.66] |
| 0.06 | 60+60 | 2.6% | **6.20%** [5.18, 7.35] | 5.95% | **6.25%** [5.23, 7.40] | 1.90% [1.35, 2.60] |

Every certificate in the 0.06 rows is wrong. The shipped procedure issues one in 8.7 runs at 30 documents, and more than one in 16 even with double the calibration data. This is not a tail case for this product: a degraded photo that the extractor reads confidently and wrongly is precisely the failure the certificate is sold against, and the mechanism is elementary — 30 clean documents cannot exclude a 5% rate of bad documents at 95% confidence (0.95^30 = 0.21), yet the field-level statistic sees ~85 clean accepted fields and a deff of ~1.2 and rejects at p ≈ 0.95^70 ≈ 0.03.

### 5.5 What the working-tree patch does and does not fix (`patched/`, 2000 trials)

| regime | patched `pipe` | λ* moved | `holm` |
|---|---|---|---|
| A1 | 2.10% [1.52, 2.83] | 0 / 2000 | 0 / 2000 |
| B2 | 3.90% [3.09, 4.84] | 0 | 0 |
| B4 | 5.75% [4.77, 6.86] | 0 | 0 |
| B5 | 3.15% [2.43, 4.01] | 0 | 0 |
| RARE 0.05/30 | 17.40% | — | — |

F3 and F4 are gone (the leak indicator is exactly zero; Holm never fires). F1 is fixed in the code (ceil). F2 is untouched and is the dominant threat.

---

## 6. Findings

| # | Finding | Severity | Evidence | Minimal fix | Status in working tree |
|---|---|---|---|---|---|
| F1 | `k_eff = round(errors/deff)` rounds the error count DOWN (incl. banker's rounding of .5 to even), while `n_eff` is floored — the only optimistic direction available. The shipped photos certificate exists only because 1.216 → 1: p = 0.0387; continuous tail 0.0515; ceil 0.1225. | **High** | calibrate.py:424 (also :291, :471); §1.3–1.4 | `math.ceil(errors/deff)` with `int(n/deff)`; **withdraw** `hard-photos-test-85d66195` / `-d07670d3` and the D-31 / README / VPC_RUNBOOK Tier-3 claims that cite them; re-run (it will refuse at δ = 0.05). | fixed (uncommitted) |
| F2 | Design effect is estimated on ALL thresh fields but applied to the ACCEPTED subset. When error clustering is confidence-dependent (confident-wrong documents) the estimate is diluted and the test's size is 1.2–3.5 × δ. | **High** | calibrate.py:581 → :594, :423; §5.3–5.4 (16.9% / 11.6% / 6.2% false certification) | In `tier3_ltt_threshold`, compute `deff_test = design_effect(accepted)` on the thresh fields at λ* (a thresh-only statistic — no leak) and use it in the test; keep the existing zero-error fallback (mean cluster size, calibrate.py:182–196), which is what makes the rare regime refuse. Measured ≤ 1.9% in every regime. Expect the photos run to refuse (0 accepted errors, ~5.4 accepted fields/doc → n_eff ≈ 30 → p ≈ 0.21). | **not fixed** |
| F3 | λ* depends on thresh-split labels through `deff` passed into the selection loop; the docstring's "function of the fit split alone" is false and `TestSelectionIsFitOnly` cannot detect it (bare call, `deff=1.0`; also, a global flip leaves `design_effect` invariant). | Medium | calibrate.py:401–402, 594; one-document flip moves λ* in 48–76% of trials; measured size impact ≈ 0 (`sel1_testD` vs `bareD`) | Use `design_effect(fit_outcomes)` (or 1.0) inside selection; add a `calibrate()`-level test that flips ONE thresh document and asserts λ* unchanged. | fixed (uncommitted) |
| F4 | `calibrate()` runs Holm on the same thresh split after an LTT refusal and certifies on either: union of two level-δ tests, bounded only at 2δ; per-certificate under the Bonferroni split this makes the joint claim 2δ. Live: Holm rescues 0.2–1.2% of trials. | Medium | calibrate.py:594–595; §5.1–5.2 `holm` column | With `fit_outcomes`, LTT is the only Tier-3 route. | fixed (uncommitted) |
| F5 | Two selection rules were evaluated against the real thresh split (edge rule vs p-minimiser, both certified) before one shipped; no dated rule freeze. Harmless if the choice truly ignored the real outcomes, but unevidenced. | Low | D-31; `reports/tier3/hard-photos-edge-rule-aa024317.json` | Record the rule id and freeze date in DECISIONS.md before the next real run; never run an alternative rule against cal_thresh again without pre-registering it. | `rule_id` added |
| F6 | The repo's validity tests cannot detect F1–F4: the 400-run Monte-Carlo uses risk 8% (not the boundary), deff = 1, the bare function, and slack δ + 0.03; the property test replicates the same `round()`. | Low | tests/test_ltt.py:79–98; tests/test_prop_calibrate.py:198–199 | Add boundary (risk = α), clustered, diluted-deff and rare-document regimes through `calibrate()`, ≥ 2000 trials, asserting rate ≤ δ + 2·binomial sd. | partly: the working tree adds `TestReviewFindings` pinning ceil, fit-split deff and no-Holm; nothing exercises the accepted-subset deff or any regime in §5.3–5.4 |
| F7 | Reproducibility: per-field calibration outcomes are not persisted, so the shipped certificate cannot be recomputed from committed artifacts (I could not recompute its accepted-subset deff). Positional signal/outcome zip was fragile (power only). | Info | report.py; bench.py:465–470 | Persist calibration outcomes (doc_id, field, confidence, correct) with the report; key signals by (doc_id, field). | zip fixed |
| F8 | Wording: "exact finite-sample PAC bound" holds only under field-exchangeability. Under clustering the deflated binomial is a plug-in approximation whose size depends on the deff estimator and where clustering sits. | Info | calibrate.py:363–371 docstring; D-31 | Say so in the docstring, the certificate flag and the deck; a document-level bound needs ≥ 59 error-free documents' worth of evidence at α = δ = 0.05, which is the honest statement of what Tier-3 costs. | not addressed |

**Things checked that hold:** document-disjoint halves (corpus.py:156–169) and duplicate rejection; the model is fitted once on cal_fit and never refit (bench.py:446–448); in-sample re-scoring of the fit split cannot invalidate the bound (§2); the Bonferroni δ/2 is decided by what was attempted, not what passed (§3); `binomial_cdf` is exact; the one-sided p-value is the correct sup over the composite null; refusals (`n_acc < 50`, gates) only ever make the procedure more conservative.

## 7. Required actions, in order

1. Withdraw the photos Tier-3 certificate and every derived claim (D-31 result paragraph, README "76.6%" line, VPC_RUNBOOK Tier-3 line, deck). The number was produced by an anti-conservative rounding and would not issue under the corrected code.
2. Apply the working-tree patch (F1, F3, F4) **plus** the accepted-subset design effect (F2). Do not ship the patch without F2: the rare-document regime is the product's own threat model and it fails at 3× δ with the patch alone.
3. Re-run calibration. If it refuses at 30 documents — it will — the remedy is calibration data (order of 60–100 documents for the photos corpus), not a procedure change. That is the honest price of a document-level guarantee, and it should be stated as such.
4. Add the Monte-Carlo regimes in F6 to CI so this class of defect cannot recur silently.
5. Persist calibration outcomes with every certificate so an auditor can recompute it.

## Appendix — files

- `mc_ltt.py` — main simulation (regimes A1–A3, B1–B5; shipped code); results `A1.json … B5.json`, logs `run_*.log`.
- `mc_fix.py` — candidate-fix evaluation; `fix_*.json`, `fix_*.log`.
- `mc_rare.py` — rare confident-wrong-document regime; loads the HEAD blob `calibrate_shipped.py`; `rare_*.json`, `rare_*.log`.
- `patched/mc_ltt_patched.py` — same as `mc_ltt.py` against the working tree; `patched/*.json`.
