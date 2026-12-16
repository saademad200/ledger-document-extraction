# Private-VPC Deployment Runbook

How to run Ledger inside a client's own environment on the client's own model key, and how the
two-step rollout (Shadow Audit → certified pilot) actually executes. The deployment is
single-tenant: the client pays inference directly and no data leaves their boundary beyond
the model call.

Every claim here matches the code as shipped; where something is not yet built it says so.

---

## 0. What gets deployed

A container that turns their documents into structured data and, for every field, tells them
whether it can be posted unattended or needs review — with a certified error bound on what it
auto-accepts, once calibrated on their data. It runs in their VPC, on their Anthropic key.

---

## 1. Prerequisites

- Docker (or a K8s cluster; a Helm chart is roadmap — today it is a single container).
- An **Anthropic API key** owned by the client — Ledger's paid path runs on `anthropic_sdk`,
  **never** the developer's personal Claude subscription (the service refuses to start in that
  combination — see §4). For strict data-residency, point the SDK backend at Anthropic on
  **Bedrock/Vertex in the client's own cloud** (wiring that backend variant is roadmap; BYOK
  direct-to-Anthropic is the shipped path).
- `poppler-utils` — already in the image (free page rendering; no paid OCR anywhere).

## 2. Build & smoke-test the image

```bash
docker build -t ledger:pilot .
docker run --rm ledger:pilot --help          # CLI entrypoint
```

## 3. Configure (environment)

| Variable | Purpose | Launch setting |
|---|---|---|
| `LEDGER_API_KEYS` | comma-separated API keys; enables auth | **set it** — see §4 |
| `LEDGER_BACKEND` | `anthropic_sdk` or `claude_cli` | **`anthropic_sdk`** in any deployment |
| `ANTHROPIC_API_KEY` | the client's model key | client-provided secret |
| `LEDGER_CONFIG_DIR` | schema directory | `/app/configs` (or a mounted dir) |
| `LEDGER_CERT_DIR` | calibration certificates | mount once calibrated (§7) |
| `LEDGER_PERSIST_TRANSCRIPTS` | write extracted values to disk | **unset** (off) unless the client accepts the retention/encryption obligation |
| `LEDGER_ALLOW_OPEN` | permit a keyless paid backend | **unset** — do not run open in production |
| `LEDGER_MAX_CONCURRENCY` | in-flight `/extract` requests per key | default `4`; `0` disables |
| `LEDGER_RATE_PER_MINUTE` | `/extract` requests per key per minute (token bucket) | default `30`; `0` disables |

## 4. The security posture, and the guards that enforce it

The service fails closed on the two dangerous configurations, at startup, by design:

- **Keys set + `claude_cli`** → refuses to start. The personal subscription is not a resale
  license, has no BAA, and no tenant separation; it must never serve client traffic.
- **Paid backend + no keys** (and no `LEDGER_ALLOW_OPEN=1`) → refuses to start. An
  unauthenticated billable extraction endpoint is an open door.

Auth: every `/extract` and `/schemas` call requires `X-API-Key: <key>` or
`Authorization: Bearer <key>` (scheme case-insensitive), constant-time compared, fail-closed.
`/health` is public and reports `"auth"` and `"transcript_persistence"` so an operator can
confirm the posture. With no keys the service logs a loud `AUTH DISABLED` warning.

Data at rest: with transcript persistence off (the default), **no client document and no
extracted value is written to disk beyond the request** — the upload temp file and page
renders are deleted, the benchmark transcript cache is disabled on the service, and OCR results
are held in memory only. Only hashes, identifiers, counts and timings ever reach logs. Up to
and including 0.2.0, the OCR text of photographed or scanned pages was written to
`.ledger_cache/ocr` in the service's working folder whatever the setting; 0.2.1 fixes this
(see the CHANGELOG for how to find and delete such a folder).

Admission control, per key: at most `LEDGER_MAX_CONCURRENCY` (default 4) extractions in
flight and `LEDGER_RATE_PER_MINUTE` (default 30) admitted per minute from a token bucket.
Over either limit the service answers `429` with a `Retry-After` header, before the upload is
read and before any billable model call. The gate is in-process (one container, one tenant)
and keys are tracked by `sha256(key)[:8]`, never by the key. `/health` reports
`"rate_limiting": "on"`; set both variables to `0` only if something upstream already limits.

Every response carries `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, a
`default-src 'none'` CSP and an `X-Correlation-Id`. An unhandled error returns only
`{"detail": "internal error", "correlation_id": ...}`; the full detail — subprocess stderr,
paths, exception text — is logged server-side under that id and nowhere else. Ingestion
refusals (`413`) name the limit that was hit, never a path.

Audit log: the `ledger.audit` logger writes one JSON line to stdout per `/extract` (and per
`401`/`429` refusal) with `correlation_id`, `key_id`, `schema_id`, `doc_hash`, `bytes`,
`status`, decision counts (`accepted`, `needs_review`, `accepted_rows`, `uncertified_rows`,
`certified`, `straight_through`), `certificate_id`, `duration_ms` and `ts`. It is value-free by
construction: never a document byte, an extracted value or the caller's filename. Ship it to
the client's SIEM with the container's stdout; if root logging is configured in the process,
the line goes to that sink instead and is not duplicated.

The one thing HSTS needs from the deployment: terminate TLS in front of the container (§5).
The header is only honoured over HTTPS.

## 5. Run the service

```bash
docker run -d --name ledger \
  -e LEDGER_API_KEYS="$(openssl rand -hex 16)" \
  -e LEDGER_BACKEND=anthropic_sdk \
  -e ANTHROPIC_API_KEY="<client key>" \
  -e LEDGER_CONFIG_DIR=/app/configs \
  -p 8000:8000 \
  --entrypoint uvicorn ledger:pilot \
  ledger.api:create_app --factory --host 0.0.0.0 --port 8000

curl -s localhost:8000/health | jq        # expect auth:"enabled", transcript_persistence:"off"
curl -s localhost:8000/schemas -H "X-API-Key: <key>" | jq
```

## 6. Step one — the Shadow Audit (label-free)

The audit needs **no labels and no certificate**. It judges the values the client's current
tool already posted against each document's own pixels, entirely with local anchoring (zero
model calls), and reports the exposure.

```bash
# their historical documents + a CSV/JSON dump of what their current tool posted
docker run --rm -v "$PWD/client_docs:/data" -v "$PWD/out:/out" \
  --entrypoint python ledger:pilot /app/scripts/shadow_audit.py \
    --corpus /data/manifest.json --schema /app/configs/invoice.json \
    --incumbent /data/incumbent.csv --id-column doc_id \
    --out /out/shadow_audit.md
```

Output: counts of **invented** (posted value on no page), **contradicted** (posted under the
wrong field's label), and **validation failures** (arithmetic that doesn't reconcile), plus
money-at-risk (the largest exposed money value per document, summed — never overlapping fields
double-counted) and page-citable examples.

Two honesty rules baked into the tool, so the number survives scrutiny on the call:
- The report states in its own words that it is an **exposure estimate, not a certified bound**
  (there are no labels).
- **Confident "invented" detection needs a native text layer.** On scanned/photographed docs,
  a value that fails to match the OCR is reported as **unverifiable**, not invented — OCR
  mangles totals and dates, and telling someone they fabricated a value that is really there
  is the one thing this product must never do (D-30). Expect this on scan-heavy corpora;
  the invention verdict is strongest on digital/emailed PDFs.

## 7. Step two — the certified pilot

Moving from the audit to a certified pilot needs a **certificate on the client's own ongoing
flow**, which requires their labelled calibration set (~200 documents; ~40 calibration — see
`reports/calibration_size_study.json`). State the labelling requirement up
front.

```bash
docker run --rm -v "$PWD/client_docs:/data" -v "$PWD/certs:/certs" \
  -e LEDGER_BACKEND=anthropic_sdk -e ANTHROPIC_API_KEY="<client key>" ledger:pilot \
  bench --corpus /data/client_manifest.json --schema /app/configs/<schema>.json \
  --alpha 0.05 --allow-tier1 --publish-certs /certs
# then restart the service with LEDGER_CERT_DIR=/certs; it now auto-accepts above the threshold
```

**Set expectations precisely** (this is a feature, not an apology). Two guarantee tiers exist,
Tier-3 is attempted first, and the client sees which one they got and why:
- **Tier-1 (`--tier tier1_practical`, or the fallback under `--allow-tier1`)** — an expectation
  bound `E[risk] ≤ α`. Maximum coverage (photos: 99.8% of fields auto-accepted, observed held-out
  risk 0.013, 93.8% of documents straight through; CORD: 99.4%, 0.027, 97.7%).
- **Tier-3 (`--tier tier3_rigorous`; the default target under `--allow-tier1`)** — a genuine
  finite-sample PAC bound `P(risk > α) ≤ δ`, earned by Learn-then-Test (D-31, audited and
  corrected in D-34): one threshold pre-selected on the fit split, tested once on the disjoint
  threshold split. It issues **only when the client's calibration data supports it**. On our own
  corpora it does not ship today: photos issued once and declined on the next run (p=0.070 vs
  δ=0.05) — reachable, not stable at 30 calibration documents; CORD declines at p=0.19. When it
  declines, the Tier-1 certificate that issues instead records the reason on its face. It is
  never silently downgraded, and `--tier tier3_rigorous` alone refuses rather than falling back.
- **The remedy is data, agreed up front:** a document-level guarantee at α=δ=0.05 needs of
  the order of 60–100 labelled calibration documents on a corpus like photos. Quote Tier-1
  numbers until the client's own calibration set has earned Tier-3.

Both are scalar-field, marginal over the calibration distribution. Line items are delivered as
reviewed output and are **not** certified (D-27). On the client's first batch, before
calibration, everything routes to review — the certified claim delivers nothing until their
data is labelled, and saying so is the product working as designed.

**What `--publish-certs` writes, and what the service will refuse (D-35).** Three files per
schema: `<id>.json` (the certificate, carrying `confidence_model_hash`), `<id>.model.json` (the
fitted scoring model it is bound to) and `<id>.scores.json` (the drift reference), plus
`<id>.line_items.json` when line items certify. Anything a run did not re-issue is withdrawn.
The service drops a certificate with no model beside it, and the engine refuses one whose
schema version, normalisation spec or model hash differ from what it is running — served
`UNCALIBRATED`, reason on every result. Never copy a certificate between deployments without
its model file.

## 8. Operating notes

- A schema/model/normalisation-spec change invalidates certificates rather than silently
  reusing an old threshold — re-run §7 after any such change.
- Drift: two layers. The engine refuses a document whose page-evidence type was not in the
  calibration set (a categorical gate), and `ledger drift --reference /certs/<id>.scores.json
  --results <batch dir>` compares a batch's score distribution to the calibration reference
  (PSI/KS, pre-registered thresholds) and exits 3 when the certificate must not be applied —
  run it on every batch before posting, and route a shifted batch to review (D-33). Wiring that
  verdict into the service itself is the engagement deliverable.
- Support and upgrades: version the image; migrate certificates on any schema change.

---

*Shipped vs roadmap is called out inline. The one-line summary: a single container, on the
client's key, auth on, transcripts off, Shadow Audit first, certificate second — and every
guarantee stated at exactly the tier that is real.*
