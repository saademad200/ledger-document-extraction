# Ledger — Elevation Plan

**Prepared:** 2026-09-01 · **Owner:** Saad · **Basis:** full codebase audit (5 specialist lenses),
the Antler pre-seed deck, and an α=0.01 verification run committed to `reports/alpha01/`.
**Status:** decisions taken; execution plan below. Supporting detail in `docs/elevation/`.

---

## 0. The one-paragraph thesis

Ledger's hard part is built: a real, adversarially-tested extraction engine with a distribution-free
calibration machine, deterministic provenance, and third-party numbers (CORD 97.3% scalar vs 67.0%
baseline; 0.0% invention on degraded photos vs 35.9%). That engine is ~90% of the deck's *technical*
claim and ~10% of its *product* claim. The single most important finding of this audit is not a
missing feature — it is that **the deck describes a stronger guarantee than the code ships, and
Ledger's entire moat is that it does not do that.** The plan therefore has one spine: **make the
certified claim true at the tier it is sold, correct every number that outran its evidence, and
route to first revenue through the one product shape that resolves the economics, the architecture,
and the security posture at the same time — a single-tenant Private-VPC "Shadow Audit."** Everything
else is sequenced behind those two moves.

---

## 1. The central finding — the honesty gap (fix before anything else)

Ledger sells *verifiability*. Five independent audits agree the verifiability *infrastructure* is
real and rare (committed reports, frozen spec/split hashes, pre-registered kill criteria, in-code
leakage guards, a culture that has twice refused to "fix" a scorer in its own favour — D-19/D-26/D-28).
But four claims currently outrun their evidence, and for this product specifically that is
existential — a technical diligence partner who reads the reports will find each one.

| # | The gap | Verified evidence | Severity |
|---|---|---|---|
| **G1** | Deck sells "finite-sample **PAC bounds** / P(Risk>α) ≤ δ" — that is the **Tier-3** guarantee. **No Tier-3 certificate has ever issued.** Every shipped cert is `tier1_practical`, an *expectation* bound `E[risk] ≤ α` with no δ. | `tier3_threshold` is `null` and `tier`=`tier1_practical` in **every** committed report (verified across all `reports/*.json`). | **Critical** |
| **G2** | Deck's "0.0000 observed error at α=0.01, 69% accepted" is placed under CORD but is a **photos** result (and is now stale: 71.2% / 0.0063 after D-36); **CORD at α=0.01 trips K3** (a pre-registered P0 release blocker): observed selective risk **1.95% > 1%**. | `reports/alpha01/` (run this session): photos coverage 0.6897 / risk 0.0000; CORD risk 0.0195, `K3.tripped=true`. | **Critical** |
| **G3** | Deck slide 3: "Guaranteed **zero** silent errors." The guarantee is *bounded* risk, not zero; observed selective risk is 0.011 (photos) / 0.025 (CORD) at α=0.05, with 1–2 silent straight-through failures in the test sets. | `document_stp.n_silent_failures` = 1 (CORD), 2 (photos). | **High** |
| **G4** | The design-effect cluster correction (`deff`≈2.5) is **displayed on every certificate but never applied** to the Tier-1 threshold that ships (only the never-issued Tier-3 uses `n_eff`). This is the mechanism behind G2. | `tier1_threshold()` takes no `deff` and uses full n (`calibrate.py:214`); its own docstring says "which is exactly why Tier 3 exists." | **Critical** |

**Two ways to close the gap — do both, in this order:**
1. **Correct the deck to match the reports today** (Tier-1 expectation bound, α=0.05, scalar scope,
   marginal over the calibration distribution; attribute the α=0.01 figure to photos; "bounded"
   not "zero"). This is a same-day edit and it makes the deck bulletproof. See §6.
2. **Then do the engineering to make the stronger claim true** — apply `deff` to the shipped bound
   (or issue a real Tier-3 certificate), so a genuine PAC/δ bound ships and the deck's original
   ambition becomes honest. This is the highest-value technical work in the plan (P0 below).

This is what "elevate to newer heights" means for *this* product: the elevation is making the
certified claim **true at the tier it is marketed**, not marketing it harder.

---

## 2. Five-lens audit — top findings

**Statistical integrity** (`docs/elevation/statistical-integrity.md`) — machinery honest and correct
(sound δ-split Bonferroni, in-code leakage control, disjoint fit/threshold splits, min-of-rows table
confidence). But: no Tier-3 ever issues (G1); `deff` computed and ignored (G4); α=0.01 CORD violates
its bound (G2); Tier-1 certs stamp a δ they don't deliver; the Tier-3 fixed-sequence step is dead
code (Holm carries all its power); drift protection is a categorical gate, not a score-distribution
monitor; confidence ECE=0.31 so the score is not a probability. **Fixable — and fixing it is the moat.**

**Security & privacy** (`docs/elevation/security.md`) — correctness engineering is strong; security
posture is pre-launch. **Critical:** no auth/authz/tenancy on the API; and the transcript cache
writes **extracted PII (field values + model reasoning) to disk in plaintext, never purged** — 1,469
files / 7.8 MB of real receipt data confirmed on the box, contradicting the code's own "stateless"
comment. "Local-only mode" and "field-level redaction" are sold in `PRODUCT.md` but **have no
implementing code**. Service defaults to the owner's *personal* Claude subscription (no BAA). None of
these may touch a paying client's documents as-is. (Blast radius today is local only — `.ledger_cache`
is gitignored and never pushed — so it is a P0 product fix, not a live breach.)

**Product** (`docs/elevation/product-roadmap.md`) — engine ≈90% of the technical claim, ≈10% of the
product claim. Win **fintech (AP/invoice) first**; the engine's core question ("post unattended vs.
review, at what real error rate?") *is* an AP question and 35.9%→0.0% invention is AP dollars.
**Cut HIPAA/healthcare and SAP from year 1.** MLP = a label-free Shadow Audit → single-tenant VPC
pilot. The deck's "10 partners + $25k MRR + SOC2 + HIPAA + 3 connectors" is four multi-month programs
on one person, and the two headline numbers imply different businesses.

**Backend architecture** (`docs/elevation/backend-architecture.md`) — the engine is already stateless
and thread-safe (proven by `BenchRunner`), so productization is assembly, not rewrite. **The
load-bearing fact:** the zero-cost `claude_cli` backend is a personal subscription and **cannot back
a paid multi-tenant API** — every paid path runs on `anthropic_sdk` with a real key, which turns the
deck's "$0 cost" into real COGS. Build first: Shadow-Audit batch runner (≈70% reuse of
`BenchRunner`/`BenchReport`), VPC packaging on the SDK/Bedrock backend, an auth+tenancy+metering
skeleton. **Do not** async-rewrite the engine (XL, zero payoff). ERP: three turnkey connectors is a
trap; ship a canonical output + signed webhook + one QuickBooks connector, and prioritise the
**read-only ERP pull** — it gives the Shadow Audit *free ground truth* and upgrades it from
"exposure estimate" to "certified leakage report a CFO acts on."

**Pricing** (`docs/elevation/pricing.md`) — measured COGS is $0.022–0.049/doc; for single-page docs
page≈doc, so at the deck's **$0.03–0.05/page the margin runs from a loss to ~64%, never 88%.** 88%
needs $0.15–0.41/doc (3–14× the deck). The deck also contains **three contradictory prices** for the
same thing ($0.03–0.05/page vs $1,250/10k vs the $1,200–6,500 tiers). 88–93.5% margin is real **only**
for the VPC model (client pays inference) and fixed-fee services — not a metered cloud API where
Ledger eats the tokens. Reconciled ladder in §7.

---

## 3. Strategic decisions taken

As Chief of Staff, with authority to decide, these are settled:

1. **Honesty first.** Correct G1–G4 in the deck **before it goes in front of another investor or
   customer.** Non-negotiable — it is the one inconsistency this product cannot survive. (§6)
2. **Make the bound real.** Fund the `deff`-applied / Tier-3 work as the top technical priority so a
   genuine PAC bound ships and the category claim becomes true. (§5 P0)
3. **Product shape = single-tenant Private VPC, not a per-page cloud API.** It is the *only* shape
   where the 90% margin, the "no PII custody," and the "no personal-subscription" problems all
   resolve at once. The cloud API is deferred until inbound demand proves it.
4. **Beachhead = fintech (accounts payable).** Cut healthcare/HIPAA and SAP from year 1.
5. **GTM = the Shadow Audit wedge**, upgraded with a read-only ERP pull for free ground truth.
6. **Reframe the raise milestone** to **3–5 paying VPC design partners → $25k+ MRR**, one ERP
   connector (QuickBooks or NetSuite), SOC2 Type I *on demand*. Same revenue, one person, honest.
7. **Pricing** = one value metric — *the certified auto-accepted document* — across a land-and-expand
   ladder (§7). Withdraw every unearned unit-economics number from the deck until measured.
8. **Confidential decks stay out of the code repo** (done: `*.pptx` gitignored).

---

## 4. Priority stack (the whole plan on one page)

Progress markers: ✅ shipped this session · ◐ partially shipped · ☐ open.

```
P0  MUST FIX BEFORE ANY CLIENT DOCUMENT OR FURTHER SEND  (days–2 wks)
    P0.1 ☐ Correct the deck: G1–G4 (Tier-1/α=0.05/scalar/marginal; α=0.01→photos; "bounded" not "zero")
         (owner action on the .pptx — exact corrections in docs/elevation/deck-corrections.md)
    P0.2 ◐ THE BOUND IS NOW VALID; IT IS NOT YET STABLE (D-31 → D-34). Learn-then-Test Tier-3 was
         built, then an independent validity audit found four defects (round-down on errors, diluted
         design effect, deff leaking into selection, Holm after LTT). All fixed; the photos Tier-3
         certificate was WITHDRAWN. Corrected procedure: Tier-3 issued once on photos (p=0.044) and
         declined on the next run (p=0.070) — reachable, not stable at 30 calibration docs. Shipped:
         photos Tier-1 τ=0.9592 (cov 99.8%, STP 93.8%, risk 0.0134); CORD Tier-1 τ=0.9183 (cov 99.4%,
         STP 97.7%, risk 0.0270), each carrying WHY Tier-3 declined. No PAC claim on either corpus.
         Monte-Carlo validity regimes now run in CI (tests/test_ltt_validity_mc.py, audit F6).
         Remaining: more calibration data is the remedy.
    P0.7 ✅ CERTIFICATE IDENTITY (D-35): model hash on every certificate, model published beside it,
         engine refuses schema/spec/model mismatch, publish withdraws stale artifacts.
    P0.8 ✅ PROVENANCE BOUNDARIES (D-36): whole-token exact matches, label check on printed text,
         adjacent-token n-grams, row guards, `{}` = failed extraction, one glyph ≠ text layer.
    P0.9 ✅ API HARDENING + SUPPLY CHAIN (SecOps): security headers, generic 500s with correlation
         ids, per-key concurrency + rate limit (429 before any upload read), value-free audit log,
         pip-audit severity gate, full-history secret scan, SBOM, SHA-pinned actions and base image.
         SECURITY.md. Remaining: audit-store/purge/retention on the API path; ingest mkdtemp leak.
    P0.3 ✅ API auth (X-API-Key / Bearer, fail-closed, open-mode announced on /health)
    P0.4 ✅ Killed the plaintext-PII cache leak (service runs cache-disabled; opt-in only); comment fixed
    P0.5 ✅ Production fails closed on personal-sub-with-keys AND paid-backend-without-keys
         (create_app guards, both directions). claude_cli remains the keyless dev default only.
    P0.6 ◐ Field-level redaction SHIPPED on the export path (`pii` flag → --redact-pii in
         CLI/JSON/CSV/parquet, complete + tested); a redacted API-response mode remains

NOW  0–6 WEEKS  — sell one audit, sign one pilot
    N1  ✅ Shadow-Audit exposure-report generator — built, validated (0 false-invention on native text;
        OCR gate D-30), adversarially reviewed + hardened (per-doc-max $ exposure, crash-safe on bad
        records). src/ledger/shadow_audit.py, scripts/shadow_audit.py, tests
    N2  ✅ Incumbent-output importer — --incumbent accepts CSV (a prospect's real export) or JSON
    N3  ◐ Batch hardening — Shadow-Audit runner now has per-doc isolation + JSONL checkpoint/
        --resume (survives crashes; one bad file no longer aborts the batch). The certified-
        pilot bench path (Batch API, cost cap) remains
    N4  ◐ Adversarial audit — an independent review of the NEW auth + Shadow Audit code ran and its
        findings (F1–F6) are fixed; a full tables/API/currency re-audit remains
    N5  ☐ Labelling loop → scoped certificate on the customer's own ~200 docs
    N6  ✅ VPC deployment + pilot runbook (docs/VPC_RUNBOOK.md); image now installs the api extra;
        §5 service flow verified live
    N7  ◐ Honest diagnostics — refusal diagnostic fixed (D-29) AND the report no longer renders a
        Tier-1 cert as a PAC bound (M1). ECE-beside-coverage surfacing remains
    N8  ☐ Fintech outreach kit + target list — start day one, runs in parallel

NEXT  6 WEEKS–6 MONTHS — make it recur and expand
    X1  One ERP connector (QuickBooks or NetSuite) + read-only pull for ground truth
    X2  ◐ Score-distribution drift monitor SHIPPED (ledger.drift: PSI/KS vs the calibration
        reference published beside each certificate, `ledger drift` CLI, exit 3 = do not apply).
        Remaining: wire the verdict into the HTTP service to auto-route shifted batches to review
    X3  Attempt line-item certification on a real customer AP corpus (publish result either way)
    X4  SOC2 Type I — only when a deal demands it
    X5  ◐ Performance, audited (docs/elevation/performance.md): native PDFs meet the 48 h / 10k-doc
        promise sequentially with a 4–350× margin; single-page scans meet it (5–8 h); MULTI-PAGE
        scanned PDFs do not sequentially (≈37 h at 3 pages, 62 h at 5). Measured remedy: a process pool
        with OCR pinned to 1–2 intra-op threads per worker (5 workers × 2 threads = 4× throughput on
        10 physical cores; the default all-threads-per-image layout is no faster than one thread).
        Order of work: ✅ rendered PNGs now deleted per document on the Shadow-Audit path (was 12–37 GB
        /tmp growth on a 10k scan run — the one operational hazard found) → the pool → a per-page evidence
        cache in anchor_value (anchoring
        cost is linear in page tokens and steep for values that miss the exact tier). Until the pool
        ships, state the 48 h promise PER PAGE for scans.
    X5  SQLite → Postgres; usage metering (read-only, pre-billing)

LATER  6–12 MONTHS — only on proven signal
    L1  Multi-tenant Cloud API + metered billing — iff inbound self-serve demand
    L2  2nd connector; SAP only if a specific enterprise deal funds it
    L3  Logistics — iff line-item cert (X3) + multi-doc-per-page segmentation land
    L4  Healthcare/HIPAA — iff a named, funded partner co-funds it + a handwriting benchmark
```

### Shipped this session (summary)
Security P0 (auth + PII-cache-off + both-direction production guards, adversarially reviewed);
the Tier-3 honesty half (α=0.01 verified, self-contradicting diagnostic fixed, D-29); the
Shadow-Audit wedge built, validated and hardened (D-30 + F1–F6); a deployable image + verified
VPC pilot runbook; CSV incumbent import; and PRODUCT.md/Dockerfile honesty fixes. Remaining
launch-critical work is the deck edit (owner, on the .pptx), the real PAC-bound LTT (careful
core change, specced in §5), N3/N5/N8, and the field-level-redaction consumer.

RICE detail and per-phase success metrics are in `docs/elevation/product-roadmap.md`.

---

## 5. The two P0 engineering tracks, in detail

**P0.2 — make the bound match the claim (statistical).** No Tier-3 certificate has ever issued, so
nothing published is the PAC bound the deck sells; every shipped cert is a Tier-1 expectation bound.
A `--tier tier3_rigorous` verification this session (no fallback) confirmed Tier-3 certifies **nothing**
on either corpus, and — critically — established *why*: it is a **multiplicity** problem, not merely
sample size (D-29). The certifying threshold is always interior to the candidate set, so the
fixed-sequence step is structurally dead (it certifies nothing from either end), and Holm's ÷m penalty
across every distinct-confidence candidate crushes the best candidate's p (~0.009) against a ~0.0003
bar. **The correct fix is proper Learn-then-Test with a pre-registered single threshold:** select the
threshold on the `cal_fit` split, then test that one threshold on the disjoint `cal_thresh` split at
full δ (m=1, no multiplicity). On the photos data the best candidate's single-test p=0.009 ≤ 0.05
would then certify a genuine PAC bound. This is a careful core change (the selection must depend on
the fit split alone; the test on the threshold split alone) — do it with the test suite as guardrail
plus an empirical re-validation that observed test risk ≤ α, never as a rushed patch. Until it ships,
the deck claims Tier-1; and **do not quote any α≤0.01 number** (CORD trips K3 there).

*Shipped this session (the safe honesty half):* the refusal diagnostic no longer contradicts itself
(it reports both the single-threshold and the multiplicity-adjusted bar), the dead fixed-sequence
step is documented as such in code, and `reports/alpha01/` + D-29 put the Tier-1-vs-Tier-3 reality on
record. What remains is the LTT wiring above.

**P0.3–P0.6 — make it safe to hold a client's documents (security).** In order: auth + tenant
scoping on `/extract` and `/schemas` (fail closed); stop the transcript cache persisting extracted
PII (disable for the service, or per-tenant + encrypted + TTL, outside the data mount) and correct
the false "no document on disk" comment; default the deployed service to `anthropic_sdk` on a real
key under a BAA (never the personal subscription); implement redaction (the `pii` field flag exists on
every `FieldSpec` — honour it in `output.py` and before caching) or remove the claim. Steps P0.3–P0.5
are the line between a demo and a system that can hold financial data; nothing in "Now" ships to a
client before them.

---

## 6. Deck corrections (concrete, backed)

Full slide-by-slide in `docs/elevation/deck-corrections.md`. The four that must change:

- **Slide 3 "Guaranteed zero silent errors" →** "Certified error rate — at most α of every
  auto-accepted field is wrong, proven on your held-out data." (True, and still category-defining.)
- **Slide 5/6 "PAC bounds / P(Risk>α)≤δ" →** **not claimable as a shipped result** (D-34). The
  procedure exists and is audited-valid; on our corpora it issued once and did not survive a scoring
  change. Say: "Two certificate tiers. Tier-3 (finite-sample PAC, P(risk>α)≤δ) is attempted first and
  issues when your calibration set supports it; otherwise a labelled Tier-1 expectation bound — never a
  silent downgrade." Quote Tier-1 numbers only: photos 99.8% coverage / 93.8% STP; CORD 99.4% / 97.7%.
- **Slide 6 α=0.01 block →** attribute the α=0.01 result explicitly to **degraded photos** and use the
  re-measured figure (71.2% accepted, observed risk 0.0063 ≤ 0.01; `reports/alpha_sweep/`) — not the stale "0.0000 / 69%" — to **degraded
  photos**; present **CORD at α=0.05** (STP 97.7%, coverage 99.6%, risk 0.025). Never imply CORD holds
  at α=0.01 (it does not — K3).
- **Slide 11 team & "279+ tests" →** founder-led + roles the raise funds (not an existing team);
  update tests to **420+**.
- **Pricing/unit-economics slides (7,8)** — replace $0.03–0.05/page and the 88–93.5% band with the §7
  ladder; the honest margin story lives in the VPC model (client pays inference), and the measured
  cost floor ($0.022–0.049/doc) is a *strength* when quoted as measured.

Add a footer to every metrics slide: *"Every number reproducible from committed reports (spec
`75fa10e0ebd5e84c`); methodology frozen before measurement."* That turns the honesty constraint into
a moat a prompt-wrapper competitor cannot copy.

---

## 7. Reconciled pricing architecture

One value metric — **the certified auto-accepted document** — across a land-and-expand ladder:

| Stage | Offer | Price | Margin reality |
|---|---|---|---|
| **Wedge** | Shadow Audit (10k historical docs → exposure/leakage report) | **~$1,500**, credited on conversion | Runs on client key or a capped spend; cost ~$220–490 |
| **Land** | Private-VPC pilot, certified on the client's ~200 labelled docs | **Tier-3 $6,500** onboarding → **$36k–120k ARR** | **90%+ genuine** — the client pays Anthropic directly (BYOK) |
| **Expand** | ERP connector + 2nd doc type / department | ARR uplift | Same VPC economics |
| **Later** | Self-serve API, *iff* demand proven | **~$0.20/doc** (≈82% now, ~92% on Batch+cache) — **never $0.03–0.05** | Ledger eats inference; price accordingly |

The fixed-fee tiers already in `PRODUCT.md` ($1,200 / $3,000 / $6,500) are the services on-ramp and
map cleanly onto Wedge/Land. Kill the standalone per-page cloud price until the cloud exists and its
production COGS is measured and committed.

---

## 8. Immediate next actions (this week)

1. **Edit the deck** per §6 (P0.1) — hours, highest leverage, unblocks fundraising honestly.
2. **Spike P0.2**: apply `deff` to `tier1_threshold`, re-run α=0.01 CORD, confirm K3 clears; decide
   Tier-1-cluster-aware vs. real-Tier-3. Commit the result to `reports/`.
3. **Prove the wedge for free** (Product R2): run the N1 exposure report against our own CORD/photos
   gold (cached transcripts, ~$0), simulate an "incumbent output," confirm it surfaces dollar-quantified
   exposure. If it doesn't produce a jaw-drop, the GTM needs rework *before* any sales call.
4. **Start fintech outreach** (N8) in parallel — no pipeline, no partners.
5. **Book the P0 security work** (auth + cache-leak) before any external document touches the service.

---

*Detailed lens reports: `docs/elevation/statistical-integrity.md`, `security.md`,
`product-roadmap.md`, `backend-architecture.md`, `pricing.md`, `deck-corrections.md`,
`claims-reconciliation.md`. α=0.01 verification: `reports/alpha01/`.*
