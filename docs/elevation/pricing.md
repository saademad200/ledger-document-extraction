# Ledger — Pricing & Unit-Economics Pressure Test

Prepared for launch + pre-seed. Discipline rule inherited from the product: **no number
quoted with more confidence than it was measured with.** Every figure below is tagged
`[MEASURED]` (traces to `reports/` / `README.md`), `[DERIVED]` (arithmetic on measured
inputs), or `[ASSUMPTION]` (labelled market input, not measured here).

---

## 1. The measured cost floor (what it actually costs to deliver)

| Source | Corpus | Cost / 1,000 docs | Cost / doc | Model mix | Backend |
|---|---|---|---|---|---|
| `reports/HEAD_TO_HEAD_CORD.md` | CORD receipts (w/ line items) | **$49.31** | **$0.0493** | Sonnet-5 Hunter + Haiku-4.5 Mapper | subscription/CLI `[MEASURED]` |
| `reports/HEAD_TO_HEAD.md` | hard-photos invoices | **$22.05** | **$0.0221** | Sonnet-5 + Haiku-4.5 | subscription/CLI `[MEASURED]` |
| `README.md` worked example | native-text invoice | $18.20 | **$0.0182** | two-pass | `[MEASURED]` single doc |

**Blended working COGS: ~$0.035/doc** `[DERIVED]` (conservative mid of the two corpus runs;
receipts cost 2.2× invoices because line items burn more tokens — this is a real segment
difference, not noise).

**Cost drivers:** two vision-LLM passes (Hunter=Sonnet-5, Mapper=Haiku-4.5), local compute,
and **free** OCR (RapidOCR) for anchoring. There is **no paid OCR line item** — confirmed in
code and product docs.

**Production backend (not yet measured).** README documents an `anthropic_sdk` backend with
**Batch API (−50%)** and **prompt caching (−90% on cached input)**. The schema + few-shot +
system prompt are the cacheable, per-job-constant portion; the document is the per-call
variable portion. A conservative projection — Batch alone on both passes — puts production
COGS at **~$0.011–0.025/doc**; Batch + caching the static prefix plausibly reaches
**~$0.010–0.015/doc**. **This is `[ASSUMPTION]` until the SDK backend is benchmarked and
committed to `reports/`.** No margin claim should lean on it before then.

Model rates used (Sep 2026): Sonnet-5 $2/$10 per MTok, Haiku-4.5 $1/$5 per MTok; Batch −50%,
caching −90% on cached input. Sources listed at end.

---

## 2. Is $0.03–0.05/page profitable at 88–93.5% margin? No. Show the math.

Gross margin at price `P` with cost `C`: `GM = (P − C) / P`. For the target corpus
(receipts/invoices) a **document is one page**, so page ≈ doc — the deck cannot hide the cost
in "pages per document."

**Margin the deck's own price actually delivers on measured COGS `[DERIVED]`:**

| Sell price | vs CORD $0.0493 | vs hard-photos $0.0221 | vs cheapest doc $0.0182 |
|---|---|---|---|
| $0.03/page | **−64% (loss)** | 26.4% | 39.3% |
| $0.04/page | 18.9% | 44.8% | 54.5% |
| $0.05/page | **1.4%** | 55.8% | 63.6% |

**Not one cell reaches 88%.** The best case — the cheapest native-text document sold at the
top of the range ($0.05) — is 63.6%. Receipts at $0.05 are **1.4%**; at $0.03 they lose money.

**What price 88% actually requires** (`P ≥ 8.33 × C`) `[DERIVED]`:

| COGS point | Price for 88% GM |
|---|---|
| cheapest native-text $0.0182 | **$0.152/doc** |
| hard-photos $0.0221 | **$0.184/doc** |
| CORD receipts $0.0493 | **$0.411/doc** |

**Conclusion:** $0.03–0.05/page at 88–93.5% margin is **not defensible on any measured cost
point.** To hit that margin the price must be ~**$0.15–0.41/doc** (3–14× the deck), *or* COGS
must fall to ≤$0.006/doc — which is below even the optimistic unmeasured production estimate.
The 88–93.5% figure is only true for the **VPC / client-key** and **fixed-fee services**
models (see §3), where Ledger does not pay for inference. It is being wrongly attached to the
metered cloud API.

**The $1,250-per-10k unit-econ number contradicts the per-page number on the same deck.**
$1,250/10k = **$0.125/doc**; $0.03–0.05/page = **$300–500/10k**. These differ by 2.5–4×. At
$0.125/doc the margin is 60.6% (CORD) to 85.4% (native-text) on measured COGS `[DERIVED]` —
still short of 88% until the production backend is measured. The 94.4% OPEX-reduction
arithmetic ((22,500−1,250)/22,500) is *internally* correct but rests on unlabelled
`[ASSUMPTION]` manual/legacy baselines and the un-reconciled $1,250.

**"Zero paid OCR slashes COGS by 80%":** unsupported. The repo never benchmarked a paid-OCR
variant, so 80% is a projection wearing a percentage sign — the exact move the product exists
to prevent. Also imprecise: Ledger uses **free** OCR, not zero OCR. Reframe to the measured
claim: *"no paid OCR fees anywhere in the pipeline; measured COGS $22–49 per 1,000 docs."*

---

## 3. Reconciled pricing architecture (one ladder, three SKUs)

The three "models" in the deck are not competitors — they are a **land-and-expand ladder**
aligned to the Shadow-Audit GTM. What must change is that their *numbers* be made mutually
consistent and each margin be attributed to the SKU that actually earns it.

```
LAND ─────────────▶ EXPAND ──────────────▶ ENTRENCH
Shadow Audit         Self-serve Cloud API    Enterprise Private VPC
fixed fee            usage / certified doc    annual license + support
(services margin)     82% now → 90%+ prod      90%+ (client pays inference)
proves the ROz        buyer pays for value     committed volume + SLA
number on their docs  delivered (auto-accept)
```

**Where the 88–93.5% margin is genuinely true:**
- **VPC**: runs in the client's VPC on the client's own API key → Ledger's COGS is
  support + license only → **90%+ is real and defensible.**
- **Fixed-fee services** (Shadow Audit, Certified Pipeline build): price ($1,200–6,500) is
  10–100× per-engagement COGS → margin is a services margin, high by construction.
- **Cloud API**: 82% now on measured COGS, **88%+ only once the SDK/batch/cache backend is
  measured.** Until then, claim 82%.

**Value metric:** price the thing the product uniquely sells — **the certified auto-accepted
(straight-through) document.** Not the page. A page is a cost unit; an auto-accepted document
is the value unit (a human review avoided). This is defensible, aligns price to value, and is
land-and-expand friendly (buyers pay more only as they safely automate more).

---

## 4. Recommended launch pricing

### 4.1 Wedge — "Shadow Audit" (repositions Tier 1 Pilot)
- **$1,500 fixed fee**, 5 business days. Run Ledger in shadow against the client's current
  process; deliver a **certified error-rate report on their own documents**, the **% safely
  auto-acceptable**, and an ROI model vs their current spend.
- **100% credited** toward first-year API/VPC spend on conversion (expiring credit = discount
  discipline).
- Why fixed-fee not usage: certification needs labelled client data + bespoke calibration —
  this is genuinely a service, and the deliverable *is* the ROI number that sells the expand.

### 4.2 Certified Pipeline build (Tier 2, unchanged) — **$3,000**
Services SKU, not COGS-bearing. Keep as the "we calibrate and hand you the review loop" step
for clients not ready for VPC.

### 4.3 Expand — Self-serve Cloud API
**Value metric: per document processed** (or, stronger, *per auto-accepted document* — buyer
pays $0 for anything routed to human review). Segment by document complexity (receipts/tables
cost 2.2× — do not average across them):

| Tier | List price | Notes |
|---|---|---|
| Standard doc (scalar-heavy) | **$0.15 / doc** | |
| Table/line-item doc | **$0.25 / doc** | reflects 2.2× COGS `[MEASURED]` |
| Volume 100k–500k / mo | **−20%** | committed |
| Volume 500k+ / mo | **−33%** | committed, routes to VPC conversation |

Recommend a **$0.20/doc blended list** as the headline. Sensitivity (§4.5) shows this holds
mid-80s% margin today and 90%+ once the production backend is measured.

### 4.4 Entrench — Enterprise Private VPC
- **$36k–120k ARR** (raise floor from $30k → $36k = clean $3k/mo). Deployed in client VPC on
  **client's own API key** → Ledger COGS ≈ support only → **90%+ gross margin, defensible.**
- **Value metric: committed annual document-volume band × number of document types × SLA
  tier.** Implied license rate $0.036–0.12/doc at 1M docs/yr `[DERIVED]` — sits correctly
  *below* self-serve because the client absorbs inference.
- **Tier 3 Production service ($6,500)** becomes the **one-time onboarding/implementation fee**
  on top of ARR (deploy, CI regression gate, drift monitoring, runbook, 30-day support).

### 4.5 Sensitivity analysis — self-serve blended, recommendation $0.20/doc

Conservative COGS = **$0.035/doc `[MEASURED]` (subscription, today)**. Production COGS =
**$0.015/doc `[ASSUMPTION]` (SDK batch+cache, to be measured).**

| Price / doc | Rev / 10k | GM @ $0.035 (today) | GM @ $0.015 (prod, projected) | vs Manual $2.25 |
|---|---|---|---|---|
| $0.16 (−20%) | $1,600 | 78.1% | 90.6% | −93% buyer cost |
| $0.18 (−10%) | $1,800 | 80.6% | 91.7% | −92% |
| **$0.20 (rec.)** | **$2,000** | **82.5%** | **92.5%** | **−91%** |
| $0.22 (+10%) | $2,200 | 84.1% | 93.2% | −90% |
| $0.24 (+20%) | $2,400 | 85.4% | 93.8% | −89% |

**Read:** at $0.20/doc the buyer still saves ~91% vs manual review — the whole wedge holds —
while Ledger earns **82.5% today**, becoming **~92% once the production backend is measured**.
This is how the deck reaches its 88–93.5% band *honestly*: at ~$0.20/doc on the production
backend, **not** at $0.03–0.05/page.

### 4.6 Discount discipline
Reuse the product's ethos: every discount tied to a **volume commitment or multi-year term**,
with an expiration. Shadow-Audit credit expires on conversion. No naked price-matching against
free-OCR baselines — the free baseline cannot certify, so it is not the same product.

---

## 5. Deck numbers to correct before the next investor/customer sees them

| # | Deck claim | Problem | Fix |
|---|---|---|---|
| 1 | **$0.03–0.05/page at 88–93.5% margin** | On measured COGS ($0.0182–0.0493/doc) the margin is **−64% to 64%**, never 88%. | Reprice to **~$0.15–0.25/doc**, or restrict the 88%+ claim to VPC/services only. |
| 2 | Three inconsistent prices: $0.03–0.05/page ($300–500/10k) vs **$1,250/10k** vs $1,200–6,500 tiers | Same deck, 2.5–4× apart; reads as not knowing the model. | Adopt the single ladder in §3–4 with **one value metric (per certified doc)**. |
| 3 | **88.0% / 93.5%** software gross margin | True for VPC + services; **unmeasured** for cloud API (needs SDK backend benchmark). Also spurious 3-sig-fig precision on estimated inputs. | Label margin **by SKU**; state cloud-API margin as **82% (measured) → target ~90% (pending production benchmark)**; drop false precision. |
| 4 | **$1,250 / 10k docs** ($0.125/doc) | Gives 60–85% margin on measured COGS, not 88%+; contradicts the per-page number. | Reconcile to the $0.15–0.25/doc self-serve or relabel as production-COGS-based and measure it. |
| 5 | **"Zero paid OCR slashes COGS by 80%"** | Never benchmarked; a projection. And it's *free* OCR, not *zero* OCR. | Replace with measured claim: **"no paid OCR fees; measured COGS $22–49 / 1,000 docs."** |
| 6 | Manual **$22,500** / Legacy IDP **$14,950** per 10k | Market `[ASSUMPTION]`, presented as fact. | Label as assumptions **with sources**; keep the (correct) 94.4% arithmetic but footnote its inputs. |
| 7 | **94.4%** net OPEX reduction | Arithmetic correct but inherits the un-reconciled $1,250 and unlabelled baselines. | Recompute once #4 and #6 are fixed; state as a range. |

**Bottom line for the raise:** the unit economics are *strong* — but the strength lives in the
**VPC (client pays inference, 90%+ real) and services** SKUs, plus a self-serve API at
**~$0.20/doc (82% now, ~90% on the production backend)**. The $0.03–0.05/page headline is the
one number that would fail exactly the kind of scrutiny this product is built to withstand;
correcting it *is* the pitch — "we price the way we certify: only what we've measured."

---

### Sources (market inputs, labelled `[ASSUMPTION]` above)
- Claude API rates, Sep 2026 (Sonnet-5 $2/$10, Haiku-4.5 $1/$5 per MTok; Batch −50%, caching −90%):
  cloudzero.com/blog/claude-pricing, platform.claude.com/docs/en/about-claude/pricing
- All COGS figures: repo `reports/HEAD_TO_HEAD_CORD.md`, `reports/HEAD_TO_HEAD.md`, `README.md` `[MEASURED]`

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
