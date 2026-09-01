# Ledger — Productization Architecture & Sequenced Plan

**Date:** 2026-09-01
**Scope:** From today's single-tenant engine to the deck's product: Developer Cloud API, Enterprise Private VPC, 48-hour Shadow Audit, ERP connectors.
**Basis:** Read of `docs/ARCHITECTURE.md`, `README.md`, `PRODUCT.md`, and source (`api.py`, `engine.py`, `bench.py`, `report.py`, `review.py`, `backends.py`, `corpus.py`, `cli.py`, `Dockerfile`, `pyproject.toml`).

Effort scale: **S** ≤ 3 days · **M** ≈ 1–2 wks · **L** ≈ 3–6 wks · **XL** ≥ 2 months. All estimates are one competent backend engineer, and assume no change to the extraction science — this is a *productization* plan, not a re-architecture of the engine.

---

## 0. What already exists (the honest inventory)

The engine is in much better shape for productization than a typical research prototype, because two things were already built for the benchmark that a cloud product needs anyway:

| Capability the product needs | Already present? | Where | Notes |
|---|---|---|---|
| Stateless per-document processing | ✅ | `LedgerEngine.process()` → `DocumentResult` | Pure function of (schema, cert, doc). No global state. |
| Thread-safe concurrent execution | ✅ | `BenchRunner._run_split` runs a `ThreadPoolExecutor(max_workers=concurrency)` over the engine | This is the proof the engine parallelizes. A fresh `Ingestor` per worker (owns a temp dir). |
| Per-document cost + token metering | ✅ | `DocumentResult.cost_usd`, tokens, cache_hits; sums all four usage fields | The billing meter already exists at the unit level. |
| Batch pipeline with progress, error isolation, deterministic re-ordering | ✅ | `BenchRunner` | "one bad file must not kill an expensive run" is already coded. |
| Accuracy/coverage/cost report as data + markdown | ✅ | `report.BenchReport`, `render_markdown` | The Shadow-Audit report renderer is 70% here. |
| Persistence: results, corrections, audit trail, purge, priors | ✅ (SQLite, single-tenant) | `review.ReviewStore` | Keyed by `(doc_hash, field_path)`. No tenant column. |
| HTTP surface with upload limits, page-bomb guard, threadpool offload | ✅ (single-tenant) | `api.py` | F8 fix already moved `engine.process` off the event loop. |
| Backend abstraction w/ transcript cache | ✅ | `backends.py` (`claude_cli`, `anthropic_sdk`) | SDK backend has Batch API (50%), prompt caching, Files API. |
| Certificate-as-artifact, per-schema load from disk | ✅ | `SchemaRegistry`, `CalibrationCertificate.load` | Multi-tenant needs this keyed by tenant, from object storage. |
| Docker image, non-root, local-only default | ✅ | `Dockerfile` | Good VPC starting point. Needs Helm + stateful services around it. |

**What is entirely absent:** auth, tenancy, rate limiting/quotas, an async job queue, horizontal-scale process model, usage aggregation/billing export, object storage, a relational DB, observability (structured logs / metrics / tracing), and any ERP integration surface.

**The single most important architectural fact for the whole plan:** the default `claude_cli` backend is a **personal Claude subscription driven through the Claude Code CLI**. It has "zero added cost" precisely because it is one human's subscription. **It cannot legally or technically back a paid, multi-tenant cloud API** — it is one credential, rate-limited as one user, with terms that are not a resale license. Every paid/multi-tenant path in this document therefore runs on the **`anthropic_sdk` backend**, on either Ledger's own API key (you pay Anthropic, mark up per page) or the customer's key (BYOK, the VPC default). This is not a small footnote: it is the difference between the deck's unit economics and a terms-of-service violation. The subscription backend stays as the dev/demo/self-serve-trial default and nothing more.

---

## 1. Multi-tenant Cloud API

### Target architecture

```
                         ┌─────────────────────────────────────────────┐
   client ──API key────▶ │  API GATEWAY / EDGE                          │
                         │  TLS · WAF · global rate-limit (per key)     │
                         └───────────────────┬─────────────────────────┘
                          ┌──────────────────▼───────────────────────┐
                          │  ledger-api  (FastAPI, N replicas)        │
                          │  authn (API key/OAuth) → tenant context   │
                          │  quota check · schema/cert resolve        │
                          │  sync /extract (small) OR enqueue (batch) │
                          └───────┬───────────────────────┬──────────┘
             sync (1 doc, <60s)   │                       │  async (batch / large)
                     ┌────────────▼──────┐        ┌───────▼─────────┐
                     │ threadpool (in-   │        │  JOB QUEUE      │  (Redis/RQ or
                     │ process worker)   │        │  jobs + status  │   SQS+Celery)
                     └────────────┬──────┘        └───────┬─────────┘
                                  │                       │  pulled by
                                  │              ┌────────▼──────────────┐
                                  │              │ ledger-worker (M pods) │
                                  │              │ BenchRunner-style pool │
                                  │              │ over LedgerEngine      │
                                  │              └────────┬──────────────┘
                                  └───────────┬───────────┘
             ┌──────────────┬─────────────────┼──────────────┬───────────────┐
             ▼              ▼                 ▼              ▼               ▼
      Postgres         Object store      Redis          anthropic_sdk    OTel
      (tenants,        (uploads,         (rate,         backend +        (logs/
       jobs, results,   reports,          quota,         transcript      metrics/
       audit, meter)    certs, schemas)   cache)         cache)          traces)
```

### Smallest change-set to the *existing* FastAPI app vs. net-new services

**Reuse / small edits to `api.py` (M total):**
- The `/extract` route body barely changes. What wraps it changes: a dependency that resolves an API key → `tenant_id`, a per-tenant `SchemaRegistry`, and a quota gate. Keep the "accepted vs needs_review vs uncertified" response shape verbatim — it is a product asset, do not flatten it for convenience.
- `SchemaRegistry` today loads from one on-disk dir at startup. Generalize to **per-tenant, lazy-loaded from object storage, LRU-cached** (`registry[tenant_id]`). Schemas and the four cert files (`<id>.json`, `<id>.line_items.json`, `<id>.model.json`) already load independently — keep that, just re-root the paths per tenant. **S–M.**
- `build_app` constructs one shared backend + `TranscriptCache`. Fine to keep as a process-level singleton, but the cache must become **tenant-namespaced** (key already includes model/system/schema/blocks; add tenant to the namespace so tenants can't probe each other's cache by hash, and so purge is per-tenant). **S.**

**Net-new services / components:**

| Component | Build | Effort | Reuse |
|---|---|---|---|
| **Auth**: API keys (hash-at-rest, prefix-visible, per-key scopes) as v1; OAuth2 client-credentials for enterprise later | net-new middleware | **M** | none in repo; standard |
| **Tenancy isolation**: `tenant_id` on every row, every object-store prefix, every cache namespace; row-level enforcement in a single data-access layer so no route can forget it | net-new | **M** | `ReviewStore` schema extends cleanly — add `tenant_id` column + composite keys |
| **Rate limiting / quotas**: token-bucket per API key at the edge; monthly page quota in Postgres, checked pre-enqueue | net-new (Redis) | **S–M** | — |
| **Async batch + job queue**: `POST /batches` → job rows + queue; `GET /batches/{id}` status; workers drain the queue | net-new | **L** | **`BenchRunner` is the worker's core** — its concurrent pool, per-doc error isolation, and result aggregation transplant directly |
| **Usage metering → billing**: aggregate `DocumentResult.cost_usd`/pages/tokens per tenant per job into a `usage` table; nightly export (Stripe metered billing) | net-new plumbing | **M** | the meter itself (`cost_usd`, tokens) already exists per doc |
| **Horizontal scaling**: split into two deployables — `ledger-api` (stateless, autoscale on RPS) and `ledger-worker` (autoscale on queue depth). Neither holds state; Postgres/Redis/object-store do | packaging | **M** | engine is already stateless & thread-safe |
| **Observability**: structured JSON logs w/ `request_id`+`tenant_id`+`job_id`, OTel traces across api→queue→worker→backend, Prometheus metrics, SLOs | net-new | **M–L** | provenance/audit fields give ready-made log context |

**Concurrency model — do not async-rewrite the engine.** The engine is synchronous, CPU/subprocess/IO-bound (poppler rasterization, OCR, a ~25s model call). It is already proven thread-safe by `BenchRunner`. The correct scale model is **process replicas × a bounded threadpool per replica**, not converting `engine.py` to `async`. A full async rewrite would be **XL** and buys nothing — the work is not asyncio-shaped. Keep sync `/extract` for single small docs behind `run_in_threadpool` (already done), and push everything batchy to the worker tier. This is the highest-leverage "don't do it" in the document.

**Realistic overall effort for a credible multi-tenant cloud MVP (auth + tenancy + quotas + async batch + metering + one worker deployable + baseline observability): L→XL (~6–9 weeks).**

---

## 2. Private VPC Deployment

Enterprise AP/finance buyers will not send historical invoices to a multi-tenant SaaS as the first step. The VPC install is not a "later" tier — for the pilot it is likely the *first* thing sold. It is also **less work than the cloud API** because it drops the two hardest cloud problems: multi-tenancy and metered billing (a single-tenant install needs neither).

### What a self-hosted install looks like

- **Packaging:** the existing Docker image is the engine unit. Add a **Helm chart** (and a `docker-compose.yml` for small installs) deploying: `ledger-api`, `ledger-worker`, Postgres (or "bring your own RDS"), Redis, and a MinIO/S3 bucket. **M.**
- **Config:** one values file — models, concurrency, α/δ defaults, retention windows, the backend choice. Ship sane defaults. **S.**
- **Secrets:** the customer's Anthropic API key (BYOK is the norm here — they pay Anthropic directly, matching PRODUCT.md's "runs on your own API key"), DB creds, object-store creds. Read from Kubernetes Secrets / mounted files / vault; **never** baked into the image. The image already runs non-root. **S.**
- **Offline / local-only operation:** already the design default (`docs/ARCHITECTURE.md` §8: "Local-only by default. Document bytes never enter logs; only hashes"). The one true external dependency is the model API. Two honest options: (a) BYOK to Anthropic egress-allowlisted from the VPC — this is not "air-gapped," say so plainly; (b) **Anthropic Bedrock/Vertex in the customer's own cloud account** via the SDK backend, which keeps traffic inside their cloud boundary and is the answer to most enterprise data-residency reviews. A genuinely air-gapped, no-model deployment is **not possible** with this architecture and must not be promised. **S–M** to wire Bedrock/Vertex as a backend variant.
- **Upgrade path:** semver the image + a **schema-versioned Postgres migration** step (Alembic). The certificate model already carries schema id+version, model version, normalisation-spec version — so an upgrade that changes any of those must **invalidate/re-issue certificates rather than silently apply an old threshold to new behavior**. Bake that check into the migration/startup. Expand-and-contract for any DB schema change; blue-green for the pods. **M.**

**Overall VPC install effort: M→L (~3–5 weeks)**, most of it Helm + Postgres migration + Bedrock backend, all reusing the engine and the existing container.

---

## 3. Shadow-Audit Batch Engine — the GTM wedge

This is the highest-leverage thing to build, and it is **mostly assembly of parts that already exist.** The Shadow Audit ingests ~10k historical documents and returns an "exposure & leakage report." `BenchRunner` + `BenchReport` are ~70% of it.

### The one design subtlety that makes it work: where ground truth comes from

`bench.py` calibrates and scores against **labels**. Historical documents don't arrive labeled — but in an AP/finance shop, **they effectively are labeled: the posted values already live in the customer's ERP** (the invoice total, PO number, supplier, dates that got keyed in). So the Shadow Audit has two modes, and both are honest:

1. **Unlabeled exposure mode (always available).** Run the engine over all 10k docs with no certificate. Emit distribution statistics, not accuracy: false-**invention** rate (anchor=`absent` — computed with zero model calls), null-contradicted rate (label printed but value missed), validation-failure rate, cross-field arithmetic failures, review-rate at candidate thresholds, and cost/throughput. This is a genuine **exposure** signal ("on X% of your historical invoices, a naive extractor would have fabricated a PO number") without claiming a certified accuracy number.
2. **ERP-corroborated mode (the killer version).** Pull the posted values back from the ERP for the same documents (see §4 — this is the *reverse* use of the connector, and it's easier than pushing). Now you have real ground truth for free: run the actual calibration, issue a certificate, and the exposure report becomes "your current process posted N documents where our engine + your own posted values disagree — here are the M we can prove were mis-keyed." That is a leakage report a CFO acts on.

**This reframes ERP integration from "output plumbing" to "free labeled data," which is worth far more.**

### What to reuse vs build

| Piece | Status | Effort |
|---|---|---|
| Concurrent batch over the engine, error isolation, progress, deterministic ordering | **reuse `BenchRunner._run_split`** | — |
| Calibration + kill-criteria + tiers | **reuse `bench.fit_and_certify`, `evaluate_kill_criteria`** | — |
| Report as data + markdown | **reuse/extend `report.BenchReport`** | S–M for the new exposure sections |
| Corpus/split/leakage-guard machinery | **reuse `corpus.py`** (splits by content hash; leakage-proof) | — |
| **Ingest at 10k scale**: stream from object storage, checkpoint/resume (a 10k job cannot restart from zero), per-doc idempotency by content hash (dedupe reruns for free — the transcript cache already helps) | **build**, on top of the worker/queue from §1 | **M** |
| **Unlabeled exposure report** (invention/miss/validation-failure/review-rate distributions, cost & 48-hr throughput projection) | **build** as a new `report` variant | **M** |
| **ERP-corroborated calibration** (map posted ERP values → ground-truth dict keyed by doc; feed existing calibration) | **build** the mapping; calibration itself is reuse | **M** |
| 48-hour SLA: throughput math. At ~25s/doc, 10k docs = ~69 worker-hours single-threaded → trivially inside 48h with even 4–8 workers; **Batch API (50% cost, `anthropic_sdk`) is the economics lever, not the latency lever** | scheduling/config | **S** |

**Shadow-Audit MVP effort: M→L (~4–6 weeks)** on top of the §1 queue/worker tier, dominated by the exposure-report design and object-store streaming — the compute core is already written and already tested.

**Honest caveat to bake into the product:** the unlabeled exposure numbers are *estimates from the engine's own signals*, not a certified bound (there are no labels). Say that in the report, in the same voice the README already uses. The ERP-corroborated version is the one that gets to carry a certificate.

---

## 4. ERP Connectors (SAP / NetSuite / QuickBooks) — realistic assessment

### Verdict: building three turnkey connectors is a **trap**. Building one output contract + one webhook + one reference connector is a **1–2 month win**.

**Why "three turnkey ERP connectors" is a trap:**
- **SAP** is not a connector, it's a program. S/4HANA OData / BAPI / IDoc, landscape-specific customizing, an SAP-certified-integration process, and a customer Basis team in the loop. This is **XL / 6–12 months and mostly not code you control.** Treat "native SAP integration" as a professional-services engagement per customer, never a product checkbox.
- **NetSuite** (SuiteTalk REST/SOAP + SuiteScript, token-based auth, per-account customization) is **L** and every account's chart-of-accounts/custom-fields differ — so the "turnkey" part is a fiction; there's always mapping work.
- **QuickBooks Online** (clean REST + OAuth2) is the only genuinely tractable one: **M**.

Each connector is also a maintenance liability (their APIs version and break) and a support-surface multiplier. Three of them, pre-revenue, would consume the entire roadmap.

### Recommended minimum viable integration surface

1. **A stable canonical output schema** — one normalized JSON document (accepted fields + provenance + certificate id + per-field decision + line items), versioned, the same for every customer regardless of destination. This already essentially exists as the `/extract` response; formalize and version it. **S.**
2. **Outbound webhooks** — on job/document completion, POST the canonical output to a customer endpoint, with **idempotency keys** (content hash) and **HMAC signatures**, retries with backoff, and a dead-letter path. This makes Ledger integrable with *any* iPaaS (Workato, Mulesoft, Zapier) the customer already runs, which is how enterprise AP integrations actually get plumbed. **M.**
3. **One reference connector: QuickBooks Online**, as a thin, separately-deployed adapter that consumes the webhook/canonical output — proving the pattern end-to-end without polluting the core. **M.**
4. **The reverse pull (highest ROI):** a read-only ERP fetch of posted values to feed the Shadow Audit's ground truth (§3). This is technically the same auth/API work as the connector but delivers the leakage report that *sells* the product. Prioritize the read path over the write path.

Point customers at the canonical output + webhook for everything else, and sell SAP/NetSuite as scoped services when a deal actually requires them. **Do not** put "SAP/NetSuite/QuickBooks connectors" on the roadmap as three equal deliverables.

---

## 5. Biggest architectural risks & the 3 things to build first

### Biggest risks (ranked)

1. **The subscription-backend cliff.** The zero-cost `claude_cli` backend cannot back a paid multi-tenant API (one credential, not a resale license, personal rate limits). The moment there's a paying tenant, everything must be on `anthropic_sdk` + a real key, and the "$0 cost / $22–49 per 1000 docs" story is now a real COGS with markup. Model this into pricing *before* selling per-page. **This is the number-one risk because it silently invalidates the deck's unit economics.**
2. **Certificate validity across tenants, documents, and upgrades.** The entire product is the certified bound. In a multi-tenant world the danger is applying a certificate to a population it wasn't calibrated on — the engine already guards this (`_evidence_supported`), but at scale you need per-tenant drift detection and automatic de-certification (PRODUCT.md Tier 3 already promises this; make it real). An upgrade that changes model/prompt/normalisation version must invalidate certs, not silently reuse them.
3. **Data governance at scale.** Local-only-by-default is designed in, but a cloud API means customer documents transiting your infra. Per-tenant isolation, encryption at rest (object store + Postgres), the existing purge path extended to object storage, retention windows, and a real answer to "where does the document go" (BYOK/Bedrock-in-their-account) are table stakes for enterprise procurement.
4. **SQLite → Postgres for concurrency.** `ReviewStore` is single-file SQLite. Fine for CLI/VPC-single-tenant, a correctness/throughput risk under concurrent multi-tenant writes. Migrate before the cloud API carries load.
5. **Cost/DoS asymmetry.** Each request triggers ~25s and real model spend. Without quotas enforced *before* enqueue, a single tenant can run up unbounded Anthropic cost. Quota-gate at admission, not after.

### The 3 things to build FIRST (fastest credible enterprise pilot)

The fastest credible pilot is **not** the multi-tenant cloud API. It is a **single-tenant VPC install that runs a Shadow Audit and hands back a leakage report.** That sequence needs:

1. **Shadow-Audit batch runner (job queue + worker + exposure report).** The wedge, and ~70% reuse of `BenchRunner`/`BenchReport`. Build the async job/queue/worker tier and the exposure-report renderer. This is the artifact that wins the room. **[L, mostly assembly]**

2. **Private VPC packaging on the `anthropic_sdk`/Bedrock backend (Helm + Postgres + object store + BYOK secrets).** This is what lets a real enterprise run the Shadow Audit on their own historical documents inside their own boundary — the only way most of them will say yes to a pilot at all. Includes the SQLite→Postgres migration and the Bedrock/Vertex backend variant. **[M–L]**

3. **Auth + tenancy + usage-metering skeleton on the FastAPI app.** Even a single-tenant pilot needs API keys, request/tenant-scoped audit logging, and the usage meter wired to the existing per-doc `cost_usd` — because it's the substrate both the cloud API and per-page billing inherit, and retrofitting tenancy after data exists is far more expensive than designing the `tenant_id` in now. Build the tenant-scoped data-access layer even if v1 has one tenant. **[M]**

Deliberately **deferred** past the pilot: the full multi-tenant self-serve cloud API (build it once the VPC pilots prove the report sells), OAuth/SSO, and every ERP connector except the **read-only pull** that feeds Shadow-Audit ground truth (build that with connector #1 because it upgrades the wedge from "exposure estimate" to "proven leakage").

---

## Appendix: effort summary

| Workstream | Effort | Reuse leverage |
|---|---|---|
| Auth + tenancy + quotas on FastAPI | M | High (registry, ReviewStore extend) |
| Async batch + job queue + worker tier | L | Very high (BenchRunner is the core) |
| Usage metering → billing export | M | High (per-doc meter exists) |
| Horizontal scaling (api/worker split) | M | Very high (engine already stateless/thread-safe) |
| Observability (logs/metrics/traces/SLOs) | M–L | Medium (audit fields help) |
| Private VPC (Helm + Postgres + secrets + Bedrock + upgrade) | M–L | High (Docker image, local-only design) |
| Shadow-Audit exposure report + 10k streaming | M–L | Very high (BenchRunner + BenchReport) |
| Canonical output + webhooks + idempotency | M | High (/extract response shape) |
| QuickBooks reference connector | M | — |
| ERP reverse-pull (ground truth) | M | Feeds existing calibration |
| SAP native integration | XL / services | Do not productize |
| NetSuite native integration | L / per-account | Do not productize as turnkey |
| **Async rewrite of the engine** | XL | **Do not do — no payoff** |

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
