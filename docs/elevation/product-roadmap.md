# Ledger — 12-Month Elevation Roadmap
**From certified engine → fundable, launchable product**

**Grounded in:** `README.md`, `PRODUCT.md`, `docs/DECISIONS.md`, `docs/WBS.md`, `docs/ACCURACY_SPEC.md`
**Audience:** solo founder, pre-seed (Antler), wants to launch soon.

---

## 0. The one-paragraph read

The hard part is already built. Ledger has a real, adversarially-tested extraction engine, a
distribution-free certification machine, deterministic provenance, and published numbers on a
third-party corpus (CORD 97.3% scalar exact match, 0.0% invention on photos vs 35.9% for free
OCR). That is a genuine, defensible wedge and it maps *exactly* onto the deck's positioning —
"verifiable AI extraction with certified error bounds." **What does not exist is a product:**
no auth, no multi-tenant cloud, no billing, no ERP connectors, no SOC2/HIPAA, one document
domain productised (invoices/receipts), and a certification story that only holds on corpora
you have labelled. The deck's 12-month milestone list (**10 design partners + $25k MRR + SAP/
NetSuite/QuickBooks + SOC2 + HIPAA**) is roughly four separate multi-month programs stacked on
one person. This roadmap keeps the wedge, cuts the heaviest promises, and routes to revenue
through the cheapest path the engine already supports: a done-with-you **Shadow Audit** that
needs *no labels and no cloud*, converting into **single-tenant Private-VPC pilots** that need
*no billing, no multi-tenancy, and no SOC2 to sign*.

---

## 1. Gap analysis — deck promise vs. repo reality

| Deck promise | Repo reality today | Gap size |
|---|---|---|
| "Verifiable AI, certified error bounds" | **Real and shipped** — Tier 1 certificate, conformal, health gates, refusal-not-degrade | ✅ none — this is the moat |
| 48-hour Shadow Audit wedge | Batch bench exists; no exposure-report layer; no importer for a customer's incumbent output | **Small–medium** (report + importer + batch hardening) |
| Fintech / Logistics / Healthcare | Invoice + CORD-receipt schemas only; strong on scalar fields | Fintech **close**; Logistics/Healthcare **far** |
| Developer Cloud API ($0.03–0.05/pg) | Single-tenant FastAPI, **no auth**, no metering, no billing | **Large** (multi-tenant + billing + self-serve) |
| Enterprise Private VPC ($30k–120k ARR) | Docker image, runs on client key, verified E2E | **Small** — this is the fast path |
| Turnkey ERP connectors SAP/NetSuite/QB | None | **Large ×3** (SAP alone is a quarter) |
| SOC2 + HIPAA | None | **Large ×2** (HIPAA the heaviest) |
| 10 design partners + $25k MRR | Zero customers, solo | See §5 — the two numbers imply different businesses |
| Certified on line items | Measured, **uncertified** (K8 tripped at 5.5%; D-27) | Known, honestly documented; scope carefully |

**Reading:** the engine is ~90% of the deck's *hard* technical claim and ~10% of its *product/
GTM* claim. The roadmap should spend almost nothing re-proving the engine and almost everything
turning it into something one person can sell, deploy, and support.

---

## 2. Which vertical to win FIRST — **Fintech (AP / invoice + expense)**

Decisive recommendation: **Fintech first. Logistics second (gated). Healthcare cut from year 1.**

| Vertical | Fit with current engine | Compliance load | Doc characteristics | Verdict |
|---|---|---|---|---|
| **Fintech (AP/expense)** | **Direct** — invoice + receipt schemas exist; scalar fields (vendor, date, total, tax, PO) are the *certified* strong suit | SOC2 (achievable, Type I first) | Native-text + scanned; scalar-dominant workflows available | **WIN FIRST** |
| Logistics | Poor *now* — BoL/POD/customs are **line-item heavy** (the uncertified class, K8) and full of **multi-doc-per-page** batch sheets (explicitly out of scope) + handwriting (unmeasured) | Lower | Tables, handwriting, batch scans | **Later, gated** on line-item cert + segmentation |
| Healthcare | Worst — forms often **handwritten (unmeasured)**; PHI liability enormous for a solo founder | **HIPAA (heaviest)** — BAA, controls, audit | Handwriting, high-stakes | **CUT year 1** |

**Why fintech is the right first beachhead, specifically:**
- The engine's core question — *"which extractions can I post without a human, and what is the
  real error rate?"* (D-01) — is **literally an accounts-payable question.** Finance buyers
  already think in "auto-post vs. review" and live in audit trails; provenance-per-field is a
  feature they can price.
- The killer number, **35.9% → 0.0% false invention**, translates directly to AP dollars:
  fabricated PO numbers, mis-posted totals, duplicate/invented line exposure. That is the
  Shadow Audit's entire pitch and it fits finance's language (leakage, exposure, controls).
- Fintech's compliance ask is **SOC2**, not HIPAA — order-of-magnitude cheaper and can be
  deferred until a deal demands it. Healthcare forces HIPAA on day one.
- You can scope first pilots to **scalar-dominant** invoice headers, where the certified claim
  is strongest, and route line items to review honestly — no new certification needed to sell.

---

## 3. The Minimum Lovable Product — run ONE real Shadow Audit, land ONE pilot

The MLP is **not** a cloud product. It is a repeatable, done-with-you audit pipeline plus a
single-tenant deployable pilot. Two artifacts:

### 3a. The Shadow Audit (label-free, wins the meeting)
The wedge's genius is that its core findings need **zero ground truth.** Invention (`absent`),
contradicted nulls (`null_contradicted`), and cross-field validation failures are all computed
deterministically against the page (D-02, D-08, D-10) — no labels required. So the audit can run
on a prospect's raw historical docs the day they hand them over.

**MLP for the audit:**
1. **Historical-output importer** — ingest the customer's incumbent extractions (CSV/export of
   what their current tool posted) keyed to their docs.
2. **Exposure report generator** — for each field the incumbent posted, run Ledger's anchor
   verdict and produce a report categorised as: *invented* (value on no page), *contradicted
   null*, *validation-failure* (sums don't reconcile), *disagreement* (Hunter≠Mapper), each with
   **dollar exposure** quantified and a page+bbox citation. This is a "diff against provenance,"
   framed as leakage/exposure. Reuse `ledger.anchor` + `ledger.validate`; new work is the report.
3. **Batch hardening for 10k docs** — resumability, per-doc failure isolation, progress + hard
   cost cap, and throughput via the `anthropic_sdk` **Batch API** on the client's key. (F8, the
   3,000-page hang, is fixed; batch *resilience* at 10k scale is the new work.) Sanity: 10k docs
   × $22–49/1k = **$220–490** — trivially fundable inside a paid audit.
4. **48-hour SLA validation** — confirm 10k docs complete in <48h wall-clock on the Batch API.

### 3b. The Pilot (certified, single-tenant, earns recurring revenue)
Converting the audit into a paying pilot needs a *certified* claim on the customer's own
ongoing flow — which requires their labelled calibration set (~200 docs, ~40 calibration;
`reports/calibration_size_study.json`). Deliver via the **Private VPC** path, not the cloud.

**MLP for the pilot:**
5. **Labelling workflow** — a lightweight loop to label ~200 of the customer's docs and issue a
   **scoped certificate** (evidence-mix bound, D-09) at their chosen α. Bake the 200-doc
   requirement into the pilot SOW exactly as `PRODUCT.md` already does for the Upwork tiers.
6. **Minimal API auth** — API-key header + rate limit + request size guard on the existing
   FastAPI service. This is the *only* auth work needed for a single-tenant deployment.
7. **VPC deployment runbook** — deploy the existing Docker image into the customer's environment
   on their key, with the review-queue (`ledger.review`) and drift de-certification surfaced.
8. **Re-run the adversarial audit** against tables + HTTP API + currency handling (open item in
   WBS, flagged as highest-value remaining work). A broken number destroys the entire "certified"
   pitch — this is trust insurance, not polish.

**What the MLP deliberately excludes:** multi-tenant cloud, billing/metering, self-serve
signup, ERP connectors, SOC2, HIPAA, line-item certification. None are required to run an audit
or sign a VPC pilot.

---

## 4. Prioritised, sequenced roadmap (RICE)

RICE = (Reach × Impact × Confidence) ÷ Effort. Reach = # of first-year deals an item unblocks
or accelerates; Impact 0.25/0.5/1/2/3; Confidence %; Effort in founder-weeks. Scores are
directional, meant for sequencing not accounting.

### 🟢 NOW — 0–6 weeks · launch-critical (everything to bill one audit + sign one pilot)

| # | Item | R | I | C | E | RICE | Notes |
|---|---|---|---|---|---|---|---|
| N1 | Exposure/leakage report generator | 8 | 3 | 90% | 1.5 | **14.4** | The thing the customer buys; mostly report layer on existing anchor/validate |
| N2 | Historical-output importer (incumbent CSV → diff) | 8 | 3 | 90% | 1.0 | **21.6** | Cheap, unlocks N1 |
| N3 | Batch hardening for 10k (resume, isolate, cost cap, Batch API) | 8 | 2 | 80% | 2.0 | **6.4** | Turns bench into a 48h audit |
| N4 | Re-run adversarial audit (tables/API/currency) | 8 | 2 | 85% | 1.5 | **9.1** | Trust insurance; open WBS item |
| N5 | Minimal API auth (key header, rate limit) | 6 | 1 | 90% | 0.5 | **10.8** | Only auth a VPC pilot needs |
| N6 | Labelling workflow → scoped certificate on customer data | 6 | 2 | 80% | 1.5 | **6.4** | Required for the *certified* pilot claim |
| N7 | VPC deployment runbook (Docker + review queue on client key) | 5 | 2 | 85% | 1.0 | **8.5** | Fastest path to recurring revenue |
| N8 | Design-partner outreach kit + fintech target list (non-code) | 8 | 2 | 70% | 1.0 | **11.2** | No pipeline = no partners; start day 1 |

**Sequence within Now:** N8 (start immediately, runs in parallel) → N2 → N1 → N3 → N4 → N5/N7
→ N6 (triggered when first pilot is verbally committed). N4 can run in parallel; it gates any
public number.

### 🟡 NEXT — 6 weeks–6 months · convert pilots to recurring revenue

| # | Item | R | I | C | E | RICE | Notes |
|---|---|---|---|---|---|---|---|
| X1 | **One** ERP connector — NetSuite **or** QuickBooks (whichever first pilots use) | 5 | 3 | 70% | 4 | **2.6** | The "expand"; posts reviewed output into their ledger. **Not SAP.** |
| X2 | Line-item certification path on a customer AP corpus | 4 | 2 | 55% | 4 | **1.1** | Unblocks itemised AP; needs enough labelled rows (D-27); may not clear |
| X3 | SOC2 **Type I** — start only when a deal demands it | 4 | 2 | 60% | 5 | **1.0** | Type II needs observation time; don't front-load |
| X4 | Production drift monitoring surfaced operationally | 4 | 1 | 80% | 1.5 | **2.1** | De-certification exists; make it visible/alerting |
| X5 | 2nd/3rd fintech schema (remittance, statement, expense) — demand-driven | 4 | 1 | 70% | 2 | **1.4** | Only build what a partner asks for |
| X6 | Usage metering (read-only, no billing yet) | 3 | 1 | 70% | 2 | **1.05** | Instrument before you monetise |

**Sequence:** X1 first (it is the expansion lever and the difference between a tool and
infrastructure). X3 only on demand. X2 is a bet — attempt it on real AP data, publish the
result either way; do not let it block revenue.

### 🔵 LATER — 6–12 months · scale, and only then broaden

| # | Item | Strategic hypothesis | Signal needed to advance |
|---|---|---|---|
| L1 | Multi-tenant Developer Cloud API + metered billing (Stripe) + self-serve | Bottoms-up developer demand exists | ≥N inbound API requests you're turning away; a design partner asking for self-serve |
| L2 | 2nd ERP connector; **SAP only if a specific enterprise deal funds it** | Enterprise expansion | A signed contract that pays for the SAP build |
| L3 | Logistics entry (BoL / POD) | Adjacent, table-heavy | Line-item certification (X2) achieved **and** multi-doc-per-page segmentation built |
| L4 | Healthcare / HIPAA | High-value, high-liability | A named, funded design partner willing to co-fund HIPAA + a handwriting benchmark |
| L5 | SOC2 Type II | Enterprise procurement | Type I complete + a deal requiring Type II |

### ❌ What we are NOT building in year 1 (and why)

| Cut | Reason | Revisit when |
|---|---|---|
| **HIPAA + Healthcare** | Heaviest compliance, worst engine fit (handwriting unmeasured), extreme PHI liability for a solo founder | A funded partner co-funds it (L4) |
| **SAP connector** | A quarter of work alone; NetSuite/QB serve mid-market fintech first | An enterprise deal pays for it (L2) |
| **Multi-tenant cloud + billing (year-1 default)** | Private VPC reaches $25k MRR with fewer, larger deals and zero billing infra | Validated self-serve demand (L1) |
| **3 connectors in 12 months** | Each is multi-month; one done well beats three half-built | After the first connector drives an expansion |
| **Line-item straight-through** | K8 tripped (5.5%), uncertified by construction on CORD (D-27) | X2 clears on a real corpus |

---

## 5. Riskiest assumptions & cheap de-risking

**R1 — "10 partners + $25k MRR + SOC2 + HIPAA + 3 connectors in 12 months (solo)."**
*This is the single most unrealistic line in the deck.* SOC2, HIPAA, and each connector (SAP
especially) are individually multi-month. Stacked on one person alongside product + sales +
delivery, the aggregate is not shippable.
- **Internal contradiction:** the two headline numbers imply *different businesses.* $25k MRR =
  **$300k ARR** ≈ **3–4 Private-VPC deals** at $30–120k. "10 design partners" implies small-ACV
  self-serve. You cannot optimise for both in year 1.
- **De-risk (reframe the milestone):** target **3–5 paying enterprise design partners on Private
  VPC → $25k+ MRR**, cut HIPAA + SAP, one connector, SOC2 only on demand. Same revenue, one
  person, honest.

**R2 — "The Shadow Audit is compelling without labels."** The whole GTM rests on this.
- **De-risk (free, this week):** run the N1 report generator against your **own** hard-photos +
  CORD corpora (you hold gold), simulate an "incumbent output," and confirm the report surfaces
  real, dollar-quantified exposure. Uses cached transcripts — near-zero cost. If it doesn't
  produce a jaw-drop, the wedge needs rework *before* any sales call.

**R3 — "The certified bound generalises to a customer's messy corpus."** Certificates are
scoped to evidence mix (D-09); a new customer's docs land `OUT OF CALIBRATION` → **0% auto-
accept** until you label their data. The "certified" promise delivers nothing on day one of a
pilot without their labelled set.
- **De-risk:** separate the two claims explicitly in every conversation — *the audit is
  label-free; certified straight-through requires ~200 labelled docs.* Put the 200-doc
  requirement in the pilot SOW (as `PRODUCT.md` already does for the Upwork tiers). Manage it as
  a feature ("we don't fake a guarantee we haven't earned"), not an apology.

**R4 — "Fintech AP is scalar; line items don't matter yet."** Many AP invoices are itemised.
Certified claim covers headers only; lines route to review (K8, D-27).
- **De-risk:** scope first pilots to **header/scalar workflows** (vendor, date, total, tax, PO),
  state plainly that lines are reviewed. Sell the certified part; deliver the rest honestly.

**R5 — "10k heterogeneous real docs process end-to-end in 48h."** Only proven on curated
corpora; multi-doc-per-page mailroom scans are out of scope.
- **De-risk:** first paid audit runs on a **1–2k real sample** before promising 10k/48h; measure
  throughput and failure rate; flag multi-doc-per-page as a known exclusion up front.

**R6 — "Production runs fine on the client's paid key."** The subscription backend has no
throughput SLA; production must use `anthropic_sdk` + Batch API.
- **De-risk:** validate Batch API throughput against the 48h SLA during the first audit; it's a
  measurement, not a build.

**R7 — Solo-founder bandwidth.** Every hand-run audit competes with product build.
- **De-risk:** productise the audit (N1–N3) so each one is *hours*, not weeks. If audits stay
  artisanal, three of them will eat the quarter.

---

## 6. Success metrics per phase

### Now (0–6 wks) — *can we sell one audit and sign one pilot?*
- ✅ 1 **paid** Shadow Audit delivered in **<48h** wall-clock on **≥2k** real customer docs
- ✅ Exposure report quantifies **$ at risk** and surfaces ≥1 invention/contradiction class the
  incumbent missed
- ✅ **1 pilot signed** (paid or LOI) off the back of the audit
- ✅ Adversarial re-audit: **0 unaddressed** release-blocking findings (K3/K4 clean)
- ✅ Scoped certificate re-issued on customer-labelled data at α=0.05 with **observed risk ≤ α**
- ✅ Fintech outreach: **≥15 qualified conversations**, **≥3 audit commitments**

### Next (6 wks–6 mo) — *does it recur and expand?*
- ✅ **3–5 paying design partners** (Private VPC) → **$25k+ MRR**
- ✅ **1 ERP connector live** (NetSuite or QuickBooks); ≥1 partner posting straight-through
- ✅ ≥1 partner at **≥40% document STP** on scalar fields on **their** corpus
- ✅ **Audit→pilot conversion ≥40%**
- ✅ SOC2 Type I underway *iff* a deal requires it (else consciously deferred)

### Later (6–12 mo) — *is it infrastructure?*
- ✅ Line-item certification achieved on ≥1 customer AP corpus **or** a documented, published
  "cannot certify" result (either is a win; a quiet skip is not)
- ✅ Developer Cloud API GA with metered billing **iff** self-serve demand validated — else a
  documented decision *not* to build it
- ✅ Net revenue expansion from ≥1 partner (2nd doc type or 2nd department)
- ✅ Logistics design partner signed **iff** L3 gates cleared
- ✅ SOC2 Type II in observation **iff** procurement requires it

---

## 7. The single biggest thing to cut or resequence

**Cut HIPAA and the entire healthcare vertical from year 1.** It is the heaviest compliance
program in the deck, the worst fit for the current engine (healthcare forms are frequently
handwritten, which is *explicitly unmeasured*), and it loads a solo founder with PHI liability
before there is a product to protect. Defer it behind a named, funded design partner (L4).

**Coupled resequence:** reach the $25k MRR milestone through **a handful of single-tenant
Private-VPC deals** rather than by building the multi-tenant Developer Cloud API + billing +
self-serve stack. The Private VPC path is *already almost shipped* (Docker + client-key backend,
verified E2E) and needs only minimal auth to become a deliverable pilot — while the cloud path
is a quarter of infrastructure that $25k MRR does not require. Build the cloud only when inbound
API demand proves it (L1).

Net effect: the year-1 plan collapses from four parallel multi-month programs (cloud+billing,
SOC2, HIPAA, ×3 connectors) to **one product surface (VPC), one connector, SOC2-on-demand**, all
funded by a repeatable audit — a plan one person can actually execute, and the fundable story is
*stronger* for being honest about it.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
