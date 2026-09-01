# Model QA Audit — Ledger statistical core

**Scope:** calibrate.py, metrics.py, confidence.py, bench.py, engine.py, corpus.py; ACCURACY_SPEC.md, DECISIONS.md (D-01..D-28); committed `reports/`.
**Constraint honored:** read-only; existing test suite run (300 tests pass); no paid benchmark run.

---

## (a) Verdict on the certified-bound claim

**The engineering discipline is genuinely excellent, but the flagship marketing claim is not backed by the evidence, and one published instance empirically violates its own guarantee.**

Two things are true at once and must not be conflated:

1. **The *machinery* is real and honestly built.** Leakage control is enforced in code (corpus.py), splits are content-hash-derived and independently recomputable, `cal_fit`/`cal_thresh` are disjoint by document, the δ-splitting across the two certificates is a sound (even conservative) Bonferroni, add-one conformal is correctly implemented, and every internal report is scrupulously labelled. The reports do not lie.

2. **The *shipped guarantee* is weaker than the deck sells, and it broke once.** The deck sells "finite-sample PAC bounds" and "bounded selective risk P(Risk > α) ≤ δ." That is the **Tier-3** guarantee. **No Tier-3 certificate has ever been issued** — `tier3_threshold` is `null` in every committed report, and every certificate that ships is `tier1_practical` (an *expectation* bound `E[risk] ≤ α`, with no δ semantics at all). Worse, the one run that pushes the bound tight — α=0.01 on CORD — **trips K3, a pre-registered P0 release blocker**: observed selective risk 1.95 % against a promised ≤ 1 %.

So: the guarantee that actually ships is **marginal and Tier-1**, not the conditional-PAC bound advertised; and it is **demonstrably not robust at small α** because the cluster correction that would protect it is computed, displayed on the certificate, and then never applied. The claim "certified error bound on everything it auto-accepts" is **overstated as stated in the deck**, and should be narrowed to "Tier-1 expectation bound at α=0.05, scalar fields, on the calibration distribution."

---

## (b) Ranked statistical risks / defects

### CRITICAL

**C1 — No Tier-3 certificate exists; the deck's PAC/δ claim is unbacked.**
Every certificate in every committed report is `tier1_practical` with `tier3_threshold: null` (all of `reports/*.json`, `reports/alpha01/*.json`; grep for `"tier": "tier3_rigorous"` returns nothing). Tier 1 (`calibrate.py:214-230`, `metrics.py:192-231`) guarantees only `E[selective risk] ≤ α` under **field** exchangeability. The deck's "finite-sample PAC bounds" and "P(Risk > α) ≤ δ" are the Tier-3 property (`calibrate.py:257-332`), which certifies nothing on any real corpus. Every headline number (97.7 % STP, the α=0.01 figures, all coverage) is a Tier-1 expectation bound obtained via the `--allow-tier1` fallback (`cli.py:145`, `bench.py:462-464`). **The product's central selling proposition is not represented by a single published number.**

**C2 — The α=0.01 CORD run violates its own guarantee (K3 tripped, P0 release blocker).**
`reports/alpha01/cord-test-ea6d124b.json`: scalar `selective_risk = 0.0195` on `test` against `alpha = 0.01`; `kill_criteria.K3.tripped = true`, `release_blocker = true`. K3 is pre-registered (ACCURACY_SPEC §5) as "certification is broken … treat as a P0 defect; no claim ships." The α=0.01 certificate accepted 461 scalar fields promising ≤ 1 % wrong and delivered 1.95 % wrong — nearly double. This is exactly "confident wrong data," the failure the product exists to prevent. The harness records it honestly; the risk is that the α=0.01 headline is quoted anyway (see D1).

**C3 — The design-effect correction is displayed on every certificate but never applied to the threshold that ships.**
`calibrate.design_effect` is computed and stored (`calibrate.py:451`, `:519-520`): the α=0.01 CORD cert shows `design_effect: 2.5038`, `n_effective: 76.68`. But **`tier1_threshold(outcomes, alpha)` takes no `deff` and uses the full n** (`calibrate.py:214`). Only `tier3_threshold` deflates by `n_eff` (`calibrate.py:289`) — and Tier 3 never issues. So every shipped certificate advertises a cluster correction (`deff`, `n_effective`) that played **no role** in choosing its threshold. This is the direct mechanism behind C2: at α=0.01 the effective sample (~77) cannot support a 1 % bound, and ignoring `deff` is why the test risk came in at 1.95 %. The displayed `n_effective` is therefore misleading — it looks like protection that was not applied.

### MEDIUM

**M1 — Tier-1 certificates advertise a δ they do not deliver.**
`bench.py:492-520` passes `delta=per_cert_delta` into `calibrate` and appends a Bonferroni flag ("this certificate holds at delta=0.025, and the joint claim … holds at delta=0.05") to *every* certificate, including Tier-1 ones. Tier 1 is an expectation bound with **no δ semantics**. A reader of the JSON sees `alpha: 0.05, delta: 0.025` + a δ-split flag and will reasonably infer a PAC guarantee that does not exist. The `.md` prose is honest ("tier1_practical … expected to be wrong"); the machine-readable certificate is not. Strip δ (or mark it N/A) on Tier-1 certs.

**M2 — The Tier-3 fixed-sequence procedure is effectively dead code, and its docstring's central claim is false.**
`calibrate.py:313-318` iterates `sorted(tested, key=lambda r: -r[2])` — most-permissive threshold (highest accepted count, highest risk) first — and `break`s at the first non-rejection. In realistic mixed-confidence data the most-permissive threshold has risk > α, so it fails immediately and fixed-sequence certifies **nothing** (verified empirically: on an 800-field synthetic set with clean separation, both the as-implemented and the direction-corrected fixed-sequence certified 0 candidates; **all** certification came from Holm). The docstring claims "FIXED-SEQUENCE is the one that matters … Holm alone … puts certification out of reach." The opposite is true in practice: Holm at δ/2 carries 100 % of Tier-3 power, and fixed-sequence contributes nothing. Validity is preserved (Holm is correctly implemented at budget δ/2, `:322-326`), so this is a **power/narrative defect, not an unsound bound** — but it means the documented reason Tier-3 "should" be reachable is wrong, and Tier-3's genuine unreachability (C1) is not the fixable thing the docstring implies.

**M3 — Distribution-shift protection is a categorical gate, not a drift monitor.**
`engine._evidence_supported` (`engine.py:225-247`) only checks whether a page's `text_layer` *kind* (e.g. `ocr` vs native) appeared in the calibration `evidence_mix`. A different-vendor, different-language, or lower-quality receipt that still OCRs is treated as fully covered, even though its fused-score distribution may have shifted underneath the threshold — the exact silent failure D-09 describes, only partially closed. The certified bound is **marginal over the calibration distribution** (CORD test+validation, Indonesian receipts, `evidence_mix: {"ocr": N}`); its transfer to a client's future documents is **conditional on distributional match** and only coarsely enforced. This is the single biggest threat to the bound holding on a client's data and it is under-defended for a product sold on that transfer.

**M4 — The confidence score is badly miscalibrated as a probability (ECE = 0.3122 on CORD).**
`reports/cord-test-8b9cd4ce`: `expected_calibration_error = 0.3122`. This does **not** break conformal thresholding (which needs only monotone ranking), so the coverage numbers stand. But any client-facing reading of the per-field "confidence" as a probability — a "97 % confident" badge, a risk score — is unsupported by an order of magnitude. Keep the score out of any probabilistic framing.

### LOW / INFO

**L1 — Small calibration n is the true binding constraint (honestly documented).** `reports/calibration_size_study.json`: `p_certifies` is 0.0 below 30 docs, 0.475 at 30, 0.95 at 40. Certification is fragile and corpus-size-bound. D-17/D-24 state this plainly. The client's first question — "minimum labelled docs to certify" — is answered for hard-photos (~40) but not per-schema.

**L2 — `false_invention` denominators are small on the safety headline.** hard-photos "0.0 % false invention" rests on `n_absent = 39` scalar cells (`reports/alpha01/hard-photos-test-2183ef52.json`). Zero of 39 is good but the confidence interval is wide; the deck should not present 0.0 % as a precise rate.

**Positives worth recording.** δ-split Bonferroni is sound and conservative (bench.py:478-492, D-25); leakage is enforced in code, not policy (corpus.py:108-124, 146-154); `cal_fit`/`cal_thresh` disjoint by document with an independent hash bit (corpus.py:156-169); add-one conformal correctly returns the min over the satisfying set, and the contiguity question is correctly answered (metrics.py:192-231); table confidence is min-of-rows not mean, with asymmetric smoothing that refuses to lift a zero-evidence fabricated row (engine.py:811-846, D-23); the tie-mass gate is ratio-based and defensible (calibrate.py:377-386); the `design_effect` zero-error fallback is conservative rather than optimistic (calibrate.py:181-193). The instrument-honesty culture (D-19, D-26, D-28: declining to "fix" a scorer in the product's favour) is real and rare.

---

## (c) Fix / measure before scaling

1. **Apply `deff` to the shipped bound, or stop shipping tight-α Tier-1 numbers.** Either deflate the Tier-1 add-one estimator by `n_eff` (pass `deff` into `tier1_threshold`), or refuse to issue any certificate at α ≤ 0.01 until Tier-3 certifies. Re-run α=0.01 CORD and confirm K3 clears; until it does, **withdraw the α=0.01 headline** (C2, C3).
2. **Stop stamping `delta` on Tier-1 certificates** (or set it null and drop the Bonferroni flag) so no reader infers a PAC bound that Tier-1 does not provide (M1).
3. **Fix or delete the fixed-sequence procedure and re-derive Tier-3 reachability.** State the minimum labelled documents at which Tier-3 (not Tier-1) certifies at α=0.05, δ=0.05 per schema. If it is unreachable at realistic corpus sizes, say so in the deck rather than implying PAC bounds ship today (M2, C1).
4. **Replace the categorical evidence gate with a score-distribution drift monitor** (PSI/KS on the fused score vs the calibration distribution) before any client deployment; route to review on drift above a pre-registered threshold (M3).
5. **Never present the per-field score as a probability** anywhere client-facing; publish the ECE beside any coverage claim (M4).
6. **Report the K3 status of every published α next to its coverage number,** so a corpus where the bound held is never quoted without the corpus where it did not (C2).

---

## (d) Deck claims: backed vs not

| Deck claim | Verdict | Basis |
|---|---|---|
| "97.7 % straight-through on CORD" | **Backed, with mandatory caveats** | `cord-test-8b9cd4ce`: `document_stp.stp = 0.977`. But it is a **Tier-1** run at α=0.05, **scalar-only scope**, line items **uncertified**, 1 silent failure. Must carry the tier-1 + scalar-only caveat the report itself carries. |
| "0.0 % false invention on degraded photos" | **Backed, small-n** | hard-photos: 0 of 39 absent scalar cells invented. True but wide CI; do not state as a precise rate (L2). |
| "0.0000 observed error at α=0.01, 69.0 % accepted" | **NOT supported as a general claim — corpus-cherry-picked** | Holds on hard-photos (`…2183ef52.json`) but the **same α=0.01 config on CORD trips K3** (1.95 % > 1 %, P0 blocker, `…ea6d124b.json`). Presenting the clean corpus without the violated one is selective (C2). |
| "finite-sample PAC bounds" / "bounded selective risk P(Risk > α) ≤ δ" | **NOT backed by any committed number** | Tier-3 certifies nowhere; every cert is Tier-1 expectation-bound (C1). |
| "first verifiable AI extraction infrastructure with certified error bounds" | **Half-true** | The *verifiability* infrastructure (committed reports, spec/split hashes, pre-registered kill criteria, in-code leakage guards) is real and strong. The *certified error bound* that actually ships is a Tier-1 expectation bound, marginal over the calibration distribution, and violated once at α=0.01. "Certified PAC bound" overstates it. |

**Bottom line:** the honesty ethos is implemented in the code and the reports far better than in most shipped ML systems — but the deck describes the Tier-3 aspiration as though it were the shipped reality, quotes an α=0.01 number whose sibling run trips a P0 blocker, and shows a cluster correction on every certificate that its threshold never used. Fix the deck to match the reports (Tier-1, α=0.05, scalar, marginal), apply or drop `deff`, and the claim becomes defensible.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
