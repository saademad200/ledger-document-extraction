# Antler Deck — Required Corrections (verified, slide-by-slide)

Only slides needing a change are listed. Every replacement is backed by a committed report.
Rationale: Ledger's category claim is "extraction you can *verify*." A single unbacked number
on this deck is the one thing that discredits the entire premise in front of a technical
diligence partner. These edits keep the story strong and make it bulletproof.

## Slide 1 — Hero
- KEEP "0.0% False Inventions on Degraded Docs"; CHANGE "95.3% True Straight-Through Processing" to
  **93.8%** (re-measured 2026-09-03 after the provenance fixes of D-36; `reports/BASELINE.json`)
  (both backed: hard-photos).
- No change needed, but ensure "degraded docs" is the labelled scope (it is).

## Slide 3 — "Guaranteed zero silent errors" → **CORRECT (C1, highest priority)**
- Current: "90% Reduction in Review Labor / Guaranteed zero silent errors."
- Problem: the guarantee is a **bounded** error rate, not zero. Observed selective risk is
  0.013 (photos) and 0.027 (CORD) at α=0.05; the test sets contain 1–2 straight-through
  documents that were wrong. "Zero" is false and is exactly the kind of overclaim the product
  exists to kill.
- Replace with: **"Certified error rate — at most α of every auto-accepted field is wrong,
  proven on your held-out data (not asserted by the model)."** Optionally: "You set α. At
  α=1% on degraded photos we accepted 71% of fields with an observed error rate of 0.6%, inside the budget."
- This is still a category-defining, honest claim.

## Slides 3 & 5 — "PAC bounds / P(Risk>α)≤δ" → **NOT claimable as a shipped result (D-34)**
- The Tier-3 (PAC) procedure exists, was independently audited, had four defects fixed, and the
  certificate issued under the defective version was **withdrawn**. Under the corrected procedure
  photos issued Tier-3 once (p=0.044) and declined on the next run (p=0.070); CORD declines. So no
  slide may present a PAC/δ number as something Ledger has delivered.
- **Say:** "Two certificate tiers. Tier-3 — a finite-sample PAC bound, P(risk>α)≤δ — is attempted
  first and issues when your calibration set supports it. Otherwise a labelled Tier-1 expectation
  bound, E[risk]≤α, with the reason Tier-3 declined written on the certificate. Never a silent
  downgrade." Then quote **Tier-1 numbers only**: photos 99.8% coverage, 93.8% STP, observed risk
  0.013; CORD 99.4% coverage, 97.7% STP, observed risk 0.027 — all at α=0.05.
- **Do not say** "finite-sample PAC bounds" in the past tense or as a headline capability without
  the "when your data supports it" clause, and do not quote any Tier-3 coverage figure. The honest
  and still-differentiating claim is that the engine *refuses* to issue the stronger guarantee when
  the data cannot support it, and says why.

## Slide 6 — the α=0.01 numbers → **CORRECT (C2, highest priority)**
- Current layout puts "0.0000 Observed Error at alpha=0.01" and "69.0% of fields" (both now stale — see below) directly
  under the "CORD-v2 Public Corpus" block, reading as a CORD result.
- Verified reality:
  - **Degraded photos @ α=0.01:** coverage **71.2%**, observed risk **0.0063** (inside the 1% budget) ✓ — re-measured
    2026-09-03 (`reports/alpha_sweep/`); the earlier run read 69% / 0.0000, and the provenance fixes of
    D-36 moved two scores across the line. Quote the current figure.
  - **CORD @ α=0.01:** observed risk **0.0195 > 0.01 — does NOT hold** (K3 release-blocker).
    CORD certifies at **α=0.05** (observed 0.027, coverage 99.4%, STP 97.7%).
- Replace slide 6 structure with two clearly-labelled columns:
  - **CORD-v2 (public, third-party): α=0.05** — scalar 97.3% vs 67.0% baseline; coverage
    99.4%; STP 97.7%; observed risk 0.027.
  - **Degraded real-world photos: α=0.01** — 98.7% exact; 0.0% false invention; **at the
    strictest 1% risk budget, 71% of fields auto-accepted, observed risk 0.0063 inside the 1% budget**; 93.8%
    STP at α=0.05.
- The dial-α story ("tighten the risk budget and Ledger simply accepts fewer, never wrong") is
  MORE compelling when honest and correctly attributed.

## Slide 11 — Team
- Current: three "Technical Leads" (ML Safety, Security, Infrastructure) — reads as an existing
  team.
- Reality: solo founder. Reframe as **"Founder-led, hiring these three roles with the raise"**
  or an advisory line. Investors accept solo-founder-at-pre-seed; a fabricated team fails
  diligence.
- Update "279+ regression tests" → **"420+"** (current).

## Slides 7, 8, 10, 12 — Forward-looking (mark clearly as roadmap, not shipped)
- Market sizing (TAM/SAM/SOM), unit economics ($1,250/10k, 94.4% OPEX cut, 88–93.5% margins),
  ERP connectors, SOC2/HIPAA, cloud API $0.03–0.05/page, VPC $30–120k ARR are **plans the raise
  funds**, not shipped features. Keep them, but ensure the visual language distinguishes
  "shipped & measured" (slides 1,3,5,6) from "roadmap" (7,8,10,12). See pricing-analyst output
  for whether the unit-economics numbers themselves are defensible.

## One-line diligence-proofing
Add a footer note on the metrics slides: *"Every number is reproducible from committed reports
(normalisation spec 75fa10e0ebd5e84c); methodology frozen before measurement."* This turns the
honesty constraint into a moat a prompt-wrapper competitor cannot copy.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
