# Ledger — Pre-Launch Security & Privacy Audit

**Scope:** FastAPI service, extraction pipeline, PII/data handling, supply chain, Docker, and SOC2/HIPAA readiness.
**Method:** Read-only source review of `src/ledger/*`, `Dockerfile`, `.github/workflows/ci.yml`, `pyproject.toml`, tests, and product docs. On-disk inspection of the live `.ledger_cache/`.
**Verdict:** The engine's *correctness* posture is genuinely strong (calibration, anchoring, hallucination barriers, provenance, parameterized SQL, non-root container). Its *security and privacy* posture is pre-alpha. The product deck promises SOC2/HIPAA, local-only mode, field-level redaction, and isolation; several of these are **claims with no implementing code**. The service must not process a paying client's financial or health documents in its current state.

---

## Remediation status (2026-09-02)

The audit above is kept as written. This table is what has been done about it since, by
finding number, with the code that closes each one.

| # | Status | Where |
|---|--------|-------|
| 1 | **Closed.** API-key auth, constant-time, fail-closed; keyed traffic refused on the personal backend | `api.py` `require_key`, `create_app` guards |
| 2 | **Closed.** Service runs with the transcript cache disabled unless `LEDGER_PERSIST_TRANSCRIPTS` is set | `api.py` `build_app` |
| 3 | **Partly closed.** Field-level redaction exists (`pii` flag, `--redact-pii`, export writers). "Local-only mode" is not possible with this architecture and is no longer claimed (`Dockerfile`, `SECURITY.md`) | `output.py`, `Dockerfile` |
| 4 | **Closed.** Per-key in-flight cap + token-bucket rate limit, `429` with `Retry-After`, before any upload read or model call | `api.py` `KeyGate` |
| 5 | **Open, narrowed.** The API now writes a value-free per-request audit line (correlation id, key id, doc hash, outcome). The append-only `ReviewStore` record, purge endpoint and retention/TTL are still not wired into the API path | `api.py` audit log; `review.py` unchanged |
| 6 | **Closed.** 50 MP render/decode cap from PDF page boxes and image headers, before rasterising or OCR | `ingest.py` `MAX_RENDER_PIXELS` |
| 7 | **Closed.** Pure-ASGI handler returns `{"detail": "internal error", "correlation_id"}` and logs the detail server-side; `413`s return `DocumentRejected.detail` (never a path) | `api.py` `HardeningMiddleware` |
| 8 | **Closed.** `uv.lock` + hash-pinned `requirements.lock` with `--require-hashes`; base image by digest; CI `pip-audit` with a severity gate, full-history `gitleaks`, syft SBOM; actions pinned to SHAs | `Dockerfile`, `ci.yml`, `scripts/audit_gate.py` |
| 9 | **Closed.** Keys + `claude_cli` refuses to start; paid backend without keys refuses to start unless `LEDGER_ALLOW_OPEN=1` | `api.py` `create_app` |
| 10 | **Closed (headers).** HSTS, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `default-src 'none'` CSP on every response. **CORS is still deliberately undefined** (no middleware = browsers block cross-origin); the policy for a future frontend is an explicit origin allowlist, never `*` with credentials | `api.py` `SECURITY_HEADERS` |
| 11 | **Open.** The `ingest()` convenience wrapper still copies renders into an un-removed `mkdtemp`. Not on the API path (`engine.process` uses the context-managed `Ingestor`) | `ingest.py` `ingest()` |

## Ranked Findings

| # | Severity | Finding | Location | CWE |
|---|----------|---------|----------|-----|
| 1 | **Critical** | No authentication, authorization, or tenant isolation on any endpoint | `api.py:156-324` | CWE-306 / CWE-862 |
| 2 | **Critical** | Extracted document contents (PII) written to plaintext transcript cache at rest, never purged — contradicts the "stateless, no client document on disk" claim | `api.py:154,207-218`; `backends.py:194-275` | CWE-312 |
| 3 | **High** | "Local-only mode" and "field-level redaction" are advertised but **do not exist in code**; every document's bytes leave the machine to Anthropic on every request | `PRODUCT.md:144`; `schema.py:60`; `extract.py:138-179`; `backends.py:70-100` | CWE-1059 (deceptive control) / privacy-by-design gap |
| 4 | **High** | No rate limiting or request quota — one caller drains the owner's Claude subscription and DoSes the service; each call is a ~25s paid model round-trip | `api.py:164-220` | CWE-770 |
| 5 | **High** | API path bypasses the append-only audit record and the GDPR purge machinery entirely; no retention/TTL anywhere | `api.py` (no `ReviewStore` use); `review.py:361` | CWE-778 / retention gap |
| 6 | **Medium** | Render/OCR DoS: pixel-flood or huge-dimension pages rasterised at 200 DPI with no output-size or memory cap | `ingest.py:343-374,378-403` | CWE-400 / CWE-409 |
| 7 | **Medium** | Backend error text (`proc.stderr[:500]`, exception strings, filenames) can surface to clients; no global exception handler | `backends.py:381-389`; `api.py:189,219-220` | CWE-209 |
| 8 | **Medium** | Supply chain: dependencies floor-pinned (`>=`) with no lockfile/hashes; base image pinned by tag not digest; no SBOM or vuln scan in CI | `pyproject.toml:8-26`; `Dockerfile:3`; `ci.yml` | CWE-1104 / CWE-1357 |
| 9 | **Medium** | SaaS default backend is `claude_cli` — client documents processed under the *owner's personal Claude subscription*, an unmanaged sub-processor with no DPA/BAA | `api.py:139,154`; `backends.py:281-289` | data-processing / CWE-668 |
| 10 | **Low** | No security response headers (HSTS, X-Content-Type-Options, etc.); no CORS policy defined (currently fail-safe, but a trap for the first frontend) | `api.py:149-153` | CWE-693 |
| 11 | **Low** | `ingest()` convenience wrapper leaks rendered page PNGs into an un-cleaned `mkdtemp` (not on the API path, but a latent PII-on-disk leak for any caller) | `ingest.py:406-418` | CWE-459 |

**Explicitly checked and found OK / not applicable:**
- **SQL injection** — every query in `review.py` is parameterized. Clean.
- **SSRF** — no URL fetching anywhere; inputs are files, not references. Not applicable.
- **Zip bombs** — no archive handling. PDF page-count bomb *is* mitigated (`ingest.py:37,310-327` cap 200 pages, counted cheaply before per-page work) and byte size is capped correctly with a streaming read (`api.py:184-190`, fixing the classic read-then-check bug).
- **Path traversal** — upload suffix is validated against an allowlist (`api.py:173-178`) and only the extension reaches `NamedTemporaryFile`; the filename is never used as a path.
- **Hardcoded secrets** — none found. `.env`, `*.key`, `credentials.json`, and the owner's `prompt.txt` are gitignored.
- **API-key hygiene (CLI backend)** — `ANTHROPIC_API_KEY` is deliberately stripped from the subprocess env (`backends.py:358`) and tools are disabled (`--tools ""`). Good.
- **Container** — runs as non-root uid 10001, slim base, `--no-install-recommends`, cache/data owned by the app user. Solid baseline.

---

## Detailed Findings

### 1. No authentication / authorization / tenancy — CRITICAL (CWE-306)
`build_app` registers `/health`, `/schemas`, and `POST /extract` with no dependency, no API key, no bearer check, no tenant scoping (`api.py:156-324`; grep for `Depends|api_key|authenticat|authoriz|tenant` returns nothing). Anyone who can reach the port can submit documents against any loaded schema and read back the extracted values. There is no notion of "customer A vs customer B," so the multi-tenant cloud API and "private VPC" story has no enforcement behind it.
- **Scenario:** The service is exposed behind a load balancer. An unauthenticated actor POSTs invoices/EOBs and harvests structured financial/health data, or simply burns quota. Two tenants sharing one deployment can read nothing of each other's *responses* (stateless per request) — but see Finding 2: they **share one cache directory**, so tenant isolation fails at rest too.
- **Fix:** Require auth on `/extract` and `/schemas` (API key or OAuth2 bearer via a FastAPI dependency). Bind every request to a tenant id; derive the cache root, any storage, and audit records from that tenant. Fail closed. This is the single most important fix — see summary.

### 2. Plaintext PII in the transcript cache, never purged — CRITICAL (CWE-312)
`build_app` constructs `get_backend(backend_name, cache=TranscriptCache())` (`api.py:154`), which writes to `./.ledger_cache` by default. `TranscriptCache.put` stores `BackendResult.as_dict()` — including `structured` (the extracted fields) and `text` (the model's full free-text reasoning) — as pretty-printed JSON on disk (`backends.py:265-270`). I confirmed on the live box: **1,469 cache files, 7.8 MB of extracted receipt contents in cleartext** (line items, merchant names, totals). The cache is keyed by content hash and is **write-once, never expired, never purged**.
- This directly contradicts the code's own comment at `api.py:205-206`: *"the service is stateless and keeps no client document on disk beyond the request."* The document *bytes* are deleted with the `NamedTemporaryFile`, but the **extracted values — the sensitive part — persist indefinitely.**
- For a HIPAA deployment this is unencrypted PHI at rest with no retention limit and no deletion path (the `purge_document` GDPR path in `review.py:361` operates on the SQLite store, which the API never touches — it does **not** clean the cache).
- **Fix:** For the service path, either disable the cache (`TranscriptCache(enabled=False)`) or make it per-tenant, encrypted at rest, and TTL-bounded with an enforced purge job. Route the cache root out of the bind-mounted `/data`. Add a deletion API that clears cache + audit for a given `doc_hash`. Correct the "no document on disk" comment — it is currently false.

### 3. "Local-only mode" and "field-level redaction" do not exist — HIGH
`PRODUCT.md:144` sells *"PII handling: local-only mode, field-level redaction, retention and purge."* In the code:
- **Field-level redaction:** `FieldSpec.pii` is defined with the description *"redacted in redacted-export mode"* (`schema.py:60`) but **no code reads it** — grep for `.pii` / `redact` across `src/` and `scripts/` finds zero consumers, and `output.py`/`cli.py` have no redaction path. The feature is a schema flag and a promise, nothing more.
- **Local-only mode:** there is no code path that extracts without calling a remote model. `extract.build_blocks` always packages the document as a `document`/`image` block of **full base64 bytes** (`extract.py:167-176`, `backends.py:70-100`) and ships it to Anthropic via the CLI or SDK backend. The Dockerfile comment *"Local-only by default. Nothing leaves the container unless the operator wires it out"* (`Dockerfile:37`) is misleading: the default `claude_cli` backend's whole job is to send the document out. (OCR/anchoring are local, but they are pre-processing, not an extraction mode.)
- **Fix:** Either build the controls or strike the claims before any regulated sale. Redaction: honor `pii` in `output.py` and in the `/extract` response, and redact before caching/logging. Local-only: implement and gate a genuinely offline backend, or rename the claim to "self-hosted, single sub-processor (Anthropic)."

### 4. No rate limiting / quota — HIGH (CWE-770)
`/extract` accepts unbounded requests. Each is an expensive (~25s, `api.py:213`) model call. There is no per-caller or global concurrency/quota control.
- **Scenario:** cost-exhaustion and denial of service — trivially, a loop of uploads drains the owner's Claude quota (Finding 9) and saturates the threadpool.
- **Fix:** per-tenant rate limits and a concurrency ceiling; reject over-quota with 429; cap in-flight extractions.

### 5. Audit record and purge are absent on the service path — HIGH
`review.py` implements a genuinely good append-only audit trail and a proof-returning `purge_document`. **The API uses neither.** A HIPAA/SOC2 auditor asking "show me the access log and the deletion evidence for this record" has nothing for API-processed documents. No retention policy or TTL exists on any store (cache or SQLite).
- **Fix:** wire `ReviewStore.record()` into `/extract` (tenant-scoped), expose an authenticated purge endpoint, and add a retention job.

### 6. Render/OCR resource exhaustion — MEDIUM (CWE-400/409)
A small PDF can declare enormous page dimensions; `_render_pdf` rasterises at 200 DPI with a 300s timeout but no cap on output pixels or memory (`ingest.py:343-374`). Image ingest opens arbitrary images and OCR decodes them; a pixel-flood image passes the byte-size gate (it is small compressed) and blows up on decode. The 200-page cap and 32 MB byte cap do **not** bound pixels.
- **Fix:** cap DPI×dimensions and total rendered bytes; set `PIL.Image.MAX_IMAGE_PIXELS` explicitly and handle the error; bound OCR input size.

### 7. Error/stderr leakage — MEDIUM (CWE-209)
`BackendError` embeds `proc.stderr[:500]` and CLI error text (`backends.py:381-389`); `TooManyPages` and size errors echo filenames (`api.py:189,219-220`). There is no global exception handler, so an unhandled `BackendError`/`ValueError` becomes a default 500 whose message can carry internal paths or environment detail.
- **Fix:** add an exception handler that returns a generic message + correlation id to the client and logs detail server-side only. Never surface subprocess stderr to callers.

### 8. Supply chain — MEDIUM (CWE-1104/1357)
Runtime deps are floor-pinned (`pydantic>=2.7`, etc.) with no lockfile or hashes, so a rebuild can silently pull a compromised or breaking transitive version. The base image is `python:3.12-slim-bookworm` by tag, not digest. CI runs ruff/mypy/pytest but no dependency vulnerability scan (`pip-audit`/`osv`), no secret scan, and no SBOM.
- **Fix:** commit a hash-pinned lock (`uv.lock`/`pip-compile --generate-hashes`), pin the base image by digest, add `pip-audit` + a secret scanner (gitleaks) + SBOM (syft) to CI with severity gates.

### 9. Client documents run on the owner's personal subscription — MEDIUM
The service default is `backend_name="claude_cli"` (`api.py:139`), i.e. every client's document is processed through the *owner's* Claude Code subscription (`backends.py:281-289`). That is an unmanaged sub-processor with no BAA/DPA, no tenant separation, and a personal quota. The `anthropic_sdk` path (client's own key) is the only defensible production posture.
- **Fix:** default the service to `anthropic_sdk` with a per-tenant key (or an org key under a signed BAA with Anthropic), and forbid `claude_cli` in the deployed service.

### 10. Missing security headers / undefined CORS — LOW (CWE-693)
No HSTS, `X-Content-Type-Options`, `X-Frame-Options`, or CSP. No CORS middleware — which is currently *fail-safe* (browsers block cross-origin), but the first person to add a frontend will reach for `allow_origins=["*"]`. Document the intended policy now.
- **Fix:** add a headers middleware; when a frontend is added, use an explicit origin allowlist, never `*` with credentials.

### 11. Un-cleaned temp render dir in `ingest()` wrapper — LOW (CWE-459)
`ingest.py:406-418` copies rendered PNGs into a `mkdtemp` that is never removed, leaving page images on disk. Not on the API path (which uses `engine.process` → context-managed `Ingestor`), but any script/CLI use of `ingest()` leaks page renders.
- **Fix:** return a managed handle or document that the caller owns cleanup.

---

## Data-Flow / Exposure Map

**What leaves the machine**
- On **every** `/extract` call: the full document, base64-encoded, as an `image`/`document` content block, to **Anthropic** — via the `claude` CLI subprocess (`claude_cli`, the service default) or the Messages API (`anthropic_sdk`). `extract.py:167-176` → `backends.py:70-100`. There is no code path that extracts without this.
- The model's structured output and free-text reasoning return over the same channel.
- Nothing else egresses (no telemetry, no third-party calls, no SSRF surface).

**Where document-derived bytes/values rest**
| Location | Contents | Encrypted? | Retention / purge | On API path? |
|----------|----------|-----------|-------------------|--------------|
| `NamedTemporaryFile` (`api.py:207`) | raw upload bytes | no | deleted at end of request | yes (correctly cleaned) |
| Ingestor temp render dir | page PNGs of the document | no | context-manager cleanup | yes (cleaned) |
| **`.ledger_cache/*.json`** | **extracted field values + model reasoning text (PII/PHI)** | **no** | **none — indefinite** | **yes (NOT cleaned) — primary exposure** |
| `ledger.sqlite` (`review.py`) | extracted values, corrections, audit; **only hashes of bytes** | no | `purge_document()` exists | **no** — API never writes it |
| Anthropic (sub-processor) | full document bytes | in transit TLS | governed by Anthropic terms; no BAA wired | yes |

The headline: the API deletes the harmless copy (raw bytes) and silently keeps the sensitive one (extracted values, cleartext, forever) in a shared, unencrypted cache.

---

## SOC2 / HIPAA Readiness Gap

**Controls that exist (credit where due)**
- Auditability *primitive*: append-only extraction record with schema/model/certificate/spec versions and per-field provenance (`review.py:40-93`, `engine.py:78-172`) — strong, but not wired to the service.
- Erasure *primitive*: `purge_document()` returns per-table deletion counts, cascade deletes on, and is tested (`review.py:144-155,361-379`) — again, not on the API path.
- Parameterized SQL throughout; document bytes never persisted to the DB (only hashes).
- Non-root, minimal container; secrets and the owner's brief gitignored; API key stripped from the CLI subprocess.
- Input hardening: size cap (streamed), page cap, suffix allowlist.

**Controls that are missing (blockers)**
1. **Access control** (SOC2 CC6.1 / HIPAA §164.312(a)) — no authN/authZ/tenancy. *Blocker.*
2. **Encryption at rest for ePHI** (HIPAA §164.312(a)(2)(iv)) — cache and SQLite are cleartext. *Blocker.*
3. **Data retention & disposal** (SOC2 CC6.5 / HIPAA §164.310(d)) — no TTL; cache never purged; purge path not reachable from the service. *Blocker.*
4. **Audit logging of access** (SOC2 CC7.2 / HIPAA §164.312(b)) — no request/access log; audit record unused on API. *Blocker.*
5. **Sub-processor / BAA** (HIPAA §164.308(b)) — Anthropic used with no BAA; service default runs on a personal subscription. *Blocker for HIPAA.*
6. **Truthful control claims** — "local-only mode" and "field-level redaction" are unimplemented; representing them to a regulated buyer is a compliance and legal risk. *Blocker.*
7. **Availability / abuse** (SOC2 A1.x) — no rate limiting, DoS surface in render path.
8. **Vulnerability management** (SOC2 CC7.1) — no dependency/secret scanning, no SBOM, unpinned deps.

**Shortest credible path to "safe to process a client's documents"**
1. **Auth + tenancy first** (Finding 1): a bearer/API-key dependency on `/extract` and `/schemas`, and a tenant id threaded into cache root, storage, and audit. Nothing else matters until this exists.
2. **Stop the silent PII-at-rest leak** (Finding 2): for the service, `TranscriptCache(enabled=False)` or a per-tenant, encrypted, TTL-bounded cache outside `/data`; fix the false "no document on disk" comment.
3. **Default the service to `anthropic_sdk` with a per-tenant key** and sign a BAA with Anthropic (Finding 9); forbid `claude_cli` in deployment.
4. **Wire audit + purge into the API** (Finding 5) and add an authenticated deletion endpoint + retention job.
5. **Correct the deck** (Finding 3): remove or actually implement "local-only" and "field-level redaction" — implementing redaction is a small, well-scoped change since `pii` already exists on every field.
6. **Rate limiting, a global exception handler, render caps, and CI scanning** (Findings 4, 6, 7, 8) — hardening once the above are in place.

Steps 1–3 are the difference between a demo and a system that can hold a client's financial or health data. Everything else is necessary but secondary to those.

---
*Internal analysis prepared for Ledger; part of `docs/ELEVATION_PLAN.md`.*
