# Antler Deck — Required Corrections (verified, slide-by-slide)

Only slides needing a change are listed. Every replacement is backed by a committed report.
Rationale: Ledger's category claim is "extraction you can *verify*." A single unbacked number
on this deck is the one thing that discredits the entire premise in front of a technical
diligence partner. These edits keep the story strong and make it bulletproof.

## Slide 1 — Hero
- KEEP "0.0% False Inventions on Degraded Docs" and "95.3% True Straight-Through Processing"
  (both backed: hard-photos).
- No change needed, but ensure "degraded docs" is the labelled scope (it is).

## Slide 3 — "Guaranteed zero silent errors" → **CORRECT (C1, highest priority)**
- Current: "90% Reduction in Review Labor / Guaranteed zero silent errors."
- Problem: the guarantee is a **bounded** error rate, not zero. Observed selective risk is
  0.011 (photos) and 0.025 (CORD) at α=0.05; the test sets contain 1–2 straight-through
  documents that were wrong. "Zero" is false and is exactly the kind of overclaim the product
  exists to kill.
- Replace with: **"Certified error rate — at most α of every auto-accepted field is wrong,
  proven on your held-out data (not asserted by the model)."** Optionally: "You set α. At
  α=1% on degraded photos we accepted 69% of fields with zero observed errors."
- This is still a category-defining, honest claim.

## Slides 3 & 5 — "PAC bounds / P(Risk>α)≤δ" → NOW TRUE for photos (D-31), state it precisely
- Previously this was an overclaim: no Tier-3 certificate had ever issued. **That changed.** A
  Learn-then-Test Tier-3 certificate issued on the degraded-photos corpus: **76.6% of fields
  auto-accepted with a finite-sample guarantee P(risk>5%) ≤ 5%, observed held-out risk 0.006**
  (`reports/tier3/hard-photos-test-85d66195`).
- **Say:** "Two certificate tiers. Tier-1 (expectation bound) maximises coverage — 99.8% on photos,
  99.6% on CORD. Tier-3 (finite-sample PAC, P(risk>α)≤δ) is the stronger promise — 76.6% coverage on
  photos. The client picks the trade." Attribute Tier-3 to **photos**; CORD is Tier-1 today.
- **Do not say** PAC/δ holds on CORD (it does not — refused at δ/2 with deff 2.5), and do not quote the
  α=0.01 figure under CORD (see Slide 6).

## Slide 6 — the α=0.01 numbers → **CORRECT (C2, highest priority)**
- Current layout puts "0.0000 Observed Error at alpha=0.01" and "69.0% of fields" directly
  under the "CORD-v2 Public Corpus" block, reading as a CORD result.
- Verified reality:
  - **Degraded photos @ α=0.01:** coverage **68.97%**, observed error **0.0000** ✓ (this is
    the source of the 69% / 0.0000 figures).
  - **CORD @ α=0.01:** observed risk **0.0195 > 0.01 — does NOT hold** (K3 release-blocker).
    CORD certifies at **α=0.05** (observed 0.025, coverage 99.6%, STP 97.7%).
- Replace slide 6 structure with two clearly-labelled columns:
  - **CORD-v2 (public, third-party): α=0.05** — scalar 97.3% vs 67.0% baseline; coverage
    99.6%; STP 97.7%; observed risk 0.025.
  - **Degraded real-world photos: α=0.01** — 98.7% exact; 0.0% false invention; **at the
    strictest 1% risk budget, 69% of fields auto-accepted with 0.0000 observed error**; 95.3%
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
(normalisation spec 4250bb3146941889); methodology frozen before measurement."* This turns the
honesty constraint into a moat a prompt-wrapper competitor cannot copy.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
