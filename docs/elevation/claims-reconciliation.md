# Deck ↔ Reality — Claims Reconciliation

Verified against committed reports (spec `4250bb3146941889`) + a fresh α=0.01 verification run
(cached transcripts). This is the honesty spine of the elevation plan. Ledger's brand is
"we do not quote unearned confidence" — so any deck claim not backed here is a launch blocker.

## BACKED by measured evidence (safe to say)
| Deck claim | Evidence |
|---|---|
| CORD scalar exact 97.3% vs 67.0% baseline | cord-test-69811c4c: 0.9732; head-to-head |
| CORD document straight-through 97.7% | doc_stp 0.9770 |
| Photos 98.7% exact, 0.0% false invention, 93.8% STP (was 95.3% before the D-36 provenance fixes) | hard-photos-5ea0d50f |
| Photos α=0.01: 0.0000 observed error, ~69% coverage | **Stale.** Re-measured 2026-09-03: coverage 0.712, observed risk 0.0063 (≤ 0.01, not zero) — `reports/alpha_sweep/` |
| Legacy OCR 49.1% photos; raw vision-LLM 49.0% CORD | ocr_baseline_hard; arXiv 2608.14639 |
| Zero paid OCR / COGS advantage | RapidOCR anchoring; measured cost/1k CORD $49.31, photos $22.05 |
| Hardened by audit (14+ failure modes) | D-01..D-28 in DECISIONS.md |
| deff 1.84–2.45 | observed 1.64–2.50 across runs |

## MUST CORRECT before the deck goes in front of anyone else
| # | Deck says | Reality | Fix |
|---|---|---|---|
| C1 | "Guaranteed zero silent errors" (slide 3) | The guarantee is **bounded** risk ≤ α, NOT zero. Observed selective risk 0.013 (photos) / 0.027 (CORD) at α=0.05; test sets show 2 (CORD) and 3 (photos) silent document failures (re-measured 2026-09-03). | Reword to "Certified error rate: at most α of auto-accepted fields wrong, proven on held-out data." Still a category-defining claim, and it is TRUE. |
| C2 | "0.0000 Observed Error at α=0.01, 69.0% of fields" placed under the **CORD** heading (slide 6) | That result is the **PHOTOS** corpus, and it is now stale: re-measured 2026-09-03 at coverage 0.712, observed risk 0.0063 (inside the 1% budget, not zero). **CORD at α=0.01 FAILS**: observed risk 0.0195 > 0.01, K3 release-blocker tripped. CORD certifies at α=0.05 (observed 0.025). | Attribute the α=0.01 result (71%, risk 0.0063) explicitly to degraded-photos; present CORD at α=0.05. Never imply CORD holds at α=0.01. |
| C3 | Team: 3 technical leads (ML Safety / Security / Infrastructure) | Solo founder (Saad). | Frame as founder + planned hires / advisory, or the roles the raise funds. Do not imply an existing team. |
| C4 | "279+ regression tests" | Now **420** passing. | Update (harmless, understated). |
| C5 | ERP connectors, SOC2, HIPAA, cloud API $0.03–0.05/page, VPC $30–120k ARR | **None built.** These are roadmap, not product. | Keep as 12-mo milestones/roadmap, clearly future-tense; the raise funds them. |

## PRODUCT vs DECK gap (what's promised vs what exists)
- **Exists:** extraction engine, Hunter/Mapper dual reading, deterministic anchoring, two-cert
  calibration (scalar + row-granularity line items), 420 tests, 2 schemas (invoice, CORD),
  single-tenant FastAPI (NO auth), CLI, Dockerfile, measured benchmarks on 2 corpora.
- **Promised, not built:** multi-tenant cloud API w/ auth+billing+quotas, async 10k-doc
  Shadow-Audit batch, private VPC install, ERP connectors, SOC2/HIPAA, PII redaction/retention
  as a real feature (only referenced), verticals beyond receipts/invoices.
- **Honest current status:** scalar fields CERTIFY on both corpora; **line items do NOT certify**
  (CORD best threshold 4 wrong of 57 accepted) — already stated honestly in README/PRODUCT.

## Business decisions taken (Chief of Staff)
1. Fix C1 and C2 in the deck **before any further investor/customer send** — non-negotiable;
   it is the one inconsistency the product cannot survive.
2. Commit the α=0.01 verification reports so the photos claim is reproducible.
3. Win **fintech (AP/invoice + receipts)** first — current capability is strongest there and
   HIPAA is a heavy, later lift. (Confirmed by the product-roadmap analysis.)
4. Treat the **Shadow-Audit batch + a real cloud API with auth/metering** as the launch-critical
   build; ERP connectors are a land-expand *Later*, not a launch gate.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
